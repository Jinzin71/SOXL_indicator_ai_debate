"""The daily briefing (decision records 23-24): live bars -> T7 frozen-card alert -> next-session
frequency by volatility quintile -> four-role commentary -> master-plan section 9 JSON + Korean
Telegram text (<= 4000 chars) -> live log.

Checks in order: data match their manifest; the as-traded close agrees with the development store
on the overlapping reference dates (else stop); a NEW final bar exists (else ``no_data`` and no
send). The final stage is always the T7 value from the alert.

Modes: ``send`` writes the live log and sends; ``dry-run`` fetches and calls Gemini for real but
never writes the live log or sends: its JSON goes to ``<log dir>/dryrun/<date>.json``. ``retry``
(the second, 00:30 UTC run) ends silently, writing nothing, when the session is already briefed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from soxl_alert.alerting import tiers as TI
from soxl_alert.features.dataset import load_scenarios
from soxl_alert.live import bear_alert as BA
from soxl_alert.live import data as D
from soxl_alert.live import debate as DB
from soxl_alert.live import debate13 as DB13
from soxl_alert.live import (
    guard,
    livelog,
    llminput,
    ma20,
    nextday,
    quant,
    repetition,
    secrets,
    swing,
    telegram,
)
from soxl_alert.live.llminput import ROLE_KO, STAGE_KO, TREND_KO, VOL_KO

TITLE = "AI 토론 (통상 해석, 검증된 예측 아님)"  # decision record 33
EXCLUDED_KO = {
    "rejected": "제외 (규칙 위반)",
    "truncated": "제외 (응답 잘림)",
    "capped": "제외 (요청 상한)",  # decision record 35
}
WHY_KO = {
    "rejected": "LLM 출력의 단계·수치·표현이 규칙과 달라 버렸다",
    "truncated": "LLM 응답이 길이 한도에서 잘려 버렸다",
    "unavailable": "LLM 호출 실패",
    "quota_rate": "Gemini 사용량 한도",  # decision record 34
    "quota_daily": "Gemini 일일 한도",
    "request_cap": "Gemini 요청 상한",  # decision record 35
    "disabled": "사용하지 않음",
}


class OverlapMismatch(RuntimeError):
    pass


def code_commit(root: Path) -> str:
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha
    r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True)
    return r.stdout.strip() or "unknown"


def _f2(v) -> str:
    return "?" if v is None else f"{float(v):.2f}"


def _barrier(alert: dict) -> str:
    """ " (기준 ±31%)" from today's T7 label barriers, or "+31% / −24%" when they differ."""
    b = alert.get("t7_barrier")
    if not b:
        return ""
    up, down = round(b["up_pct"]), round(-b["down_pct"])
    return f" (기준 ±{up}%)" if up == down else f" (기준 +{up}% / −{down}%)"


def _recent(nd: dict) -> str:
    """The recent 3-year part of the next-day line (decision record 26)."""
    rc = nd.get("recent")
    if not rc:
        return " · 최근 3년 계산 불가"
    if rc["insufficient"]:
        return f" · 최근 3년 표본 부족 ({rc['rows']}행)"
    return (
        f" · 최근 3년 {rc['event_rate_pct']}% "
        f"(최근 상승 {rc['up_rate_pct']}% / 하락 {rc['down_rate_pct']}%)"
    )


def next_day_facts(nd: dict) -> dict:
    """The LLM input ``next_day``: the fixed table's numbers, and the recent ones unless the
    sample is short (then only its size)."""
    out = {
        k: nd[k] for k in ("vol_rank", "quintile", "event_rate_pct", "up_rate_pct", "down_rate_pct")
    }
    out["history_period"] = dict(nextday.HISTORY_PERIOD)
    rc = nd.get("recent")
    if rc:
        out["recent_window_sessions"] = rc["window_sessions"]
        out["recent_rows"] = rc["rows"]
        out["recent_sample_short"] = rc["insufficient"]
        if not rc["insufficient"]:
            for k in ("event_rate_pct", "up_rate_pct", "down_rate_pct"):
                out[f"recent_{k}"] = rc[k]
    return out


def excluded_text(x: dict | None) -> str:
    """ "제외 (사유)" of an excluded item (decision record 37)."""
    x = x or {}
    if x.get("code") in EXCLUDED_KO:
        return EXCLUDED_KO[x["code"]]
    return f"제외 ({x.get('reason') or '사유 없음'})"


def commentary_lines_v13(c: dict) -> list[str]:
    """The live-v13 layout (decision record 37): [추세·국면], [스윙], [교차 토론], 결론:. An
    excluded item reads "제외 (사유)"; an answer skipped for want of its critique is not shown."""
    ex = c.get("excluded") or {}
    out = []
    for g, roles in DB13.GROUPS.items():
        out.append(f"[{DB13.GROUP_KO[g]}]")
        for r in roles:
            if r in c["opinions"]:
                out.append(f"- {ROLE_KO[r]}: {c['opinions'][r]}")
            elif r in ex:
                out.append(f"- {ROLE_KO[r]}: {excluded_text(ex[r])}")
    out.append("[교차 토론]")
    crit = c.get("critiques") or {}
    skipped = [k for k in DB13.CROSS if ex.get(k, {}).get("code") == "skipped"]
    if not crit and len(skipped) == len(DB13.CROSS):
        out.append(f"- {excluded_text(ex[skipped[0]])}")
    for k, (speak, to) in DB13.CROSS.items():
        arrow = f"{DB13.GROUP_KO[speak]} → {DB13.GROUP_KO[to]}"
        if k in crit:
            target = ROLE_KO[crit[k]["target"]]
            out.append(f"- {arrow}({target} 의견): {crit[k]['text']}")
            a = DB13.ANSWER_OF[k]
            if a in (c.get("answers") or {}):
                out.append(f"- 답변({target}): {c['answers'][a]}")
            elif a in ex and ex[a].get("code") != "skipped":
                out.append(f"- 답변({target}): {excluded_text(ex[a])}")
        elif k in ex and k not in skipped:
            out.append(f"- {arrow}: {excluded_text(ex[k])}")
    if c.get("conclusion"):
        out.append("결론:")
        out += [f"- {DB13.CONCLUSION_KO[p]}: {c['conclusion'][p]}" for p in DB13.CONCLUSION]
    elif "conclusion" in ex:
        out.append(f"결론: {excluded_text(ex['conclusion'])}")
    return out


def commentary_lines(c: dict) -> list[str]:
    """The AI 토론 lines (decision record 29): opinions, critique, answer, summary; a failed round
    reads "제외", a skipped answer is not shown. A live-v13 commentary has its own layout."""
    if c.get("format") == "v13":
        return commentary_lines_v13(c)
    excluded = c.get("excluded") or {}
    out = []
    for role in DB.OPINION_ROLES:
        if role in c["opinions"]:
            out.append(f"- {ROLE_KO[role]}: {c['opinions'][role]}")
        elif role in excluded:
            out.append(f"- {ROLE_KO[role]}: {EXCLUDED_KO[excluded[role]['code']]}")
    crit = c.get("critique")
    if crit:
        target = ROLE_KO[crit["target"]]
        out.append(f"- 비판({target} 의견): {crit['text']}")
        if c.get("answer") is not None:
            out.append(f"- 답변({target}): {c['answer']}")
        elif excluded.get("answer", {}).get("code") in EXCLUDED_KO:
            out.append(f"- 답변({target}): {EXCLUDED_KO[excluded['answer']['code']]}")
    elif "critic" in excluded:
        out.append(f"- 비판: {EXCLUDED_KO[excluded['critic']['code']]}")
    if c.get("summary"):
        out.append(f"요약: {c['summary']}")
    elif excluded.get("summary", {}).get("code") in EXCLUDED_KO:  # decision record 35
        out.append(f"요약: {EXCLUDED_KO[excluded['summary']['code']]}")
    return out


def message(
    alert: dict,
    facts: dict,
    nd: dict | None,
    commentary: dict,
    arith: dict | None = None,
    sw: dict | None = None,
    bear: dict | None = None,
) -> str:
    h = alert["horizons"]["3d"] or {}
    stage = h.get("status", "ABSTAIN")
    o = [f"[SOXL 브리핑] {alert['as_of']} (미국 종가 기준)"]
    top = BA.transition_line(bear)  # decision record 38: the day the bear alert changes
    if top:
        o.append(top)
    o.append("")
    if stage == "ABSTAIN":
        o.append(f"3일 내 큰 변동 경보: 판단 보류 ({h.get('reason', '사유 없음')})")
    else:
        o.append(f"3일 내 큰 변동 경보: {STAGE_KO.get(stage, stage)}" + _barrier(alert))
    if nd:
        o.append(
            f"다음 거래일 ±5% 이상: 같은 변동성 구간 과거 {nd['event_rate_pct']}%" + _recent(nd)
        )
    else:
        o.append("다음 거래일 ±5% 이상: 계산 불가 (변동성 순위 없음)")
    reg = alert.get("regime") or {}
    if reg:
        o.append(
            f"국면: {VOL_KO.get(reg.get('volatility'), reg.get('volatility'))} · "
            f"{TREND_KO.get(reg.get('trend'), reg.get('trend'))}"
        )
    if arith:  # the 20-day line arithmetic, right below the regime line (decision record 32)
        o.append(arith["line"])
    if sw:  # the swing conditions, right below the 20-day line (decision record 37)
        o.append(sw["line"])
    if bear is not None:  # decision record 38: bear alert and rebound, right below the swing line
        o.append(BA.line(bear))
        o.append(BA.REBOUND_LINE)
    t = (facts or {}).get("technical") or {}
    if t:
        chg = t["change_pct_1d"]
        chg = "전일 대비 확인 불가" if chg is None else f"{chg:+.2f}%"
        o.append(f"종가 {_f2(t['close'])} ({chg}) | E밴드 {_f2(t['e_lower'])}~{_f2(t['e_upper'])}")
        o.append(
            f"RSI {_f2(t['rsi'])} / Signal {_f2(t['rsi_signal'])} | "
            f"Sto %K {_f2(t['sto_k'])} / %D {_f2(t['sto_d'])}"
        )
    r = (facts or {}).get("regime") or {}
    if r.get("vix") is not None:
        rank = r.get("vix_rank_252")
        pct = "?" if rank is None else f"{round(100 * rank)}%"
        o.append(f"VIX {_f2(r['vix'])} (1년 순위 {pct})")
    o += ["", TITLE]
    if commentary and commentary.get("valid"):
        o += commentary_lines(commentary)
    else:
        o.append(f"없음 ({WHY_KO.get((commentary or {}).get('code'), '사용하지 않음')})")
    text = "\n".join(o)
    return text if len(text) <= telegram.MAX_CHARS else text[: telegram.MAX_CHARS - 1] + "…"


def run(
    root: Path,
    cfg: dict,
    now_utc: dt.datetime,
    *,
    send: bool = False,
    deliver: bool = True,
    retry: bool = False,
    fetch: bool = True,
    use_llm: bool = True,
    log_path: Path | None = None,
    out_dir: Path | None = None,
    signals_path: Path | None = None,
    env=None,
    getter=D.http_get,
    sleep=None,
    generate=None,
    post=telegram.http_post,
    say=print,
) -> dict:
    root = Path(root)
    log = Path(log_path) if log_path else root / livelog.REL
    dry = not send
    out_dir = log.parent / "dryrun" if dry else Path(out_dir) if out_dir else log.parent / "briefs"

    def write(entry):
        if not dry:
            livelog.append(log, entry)

    expected = D.last_final_session(now_utc)
    # send / retry on a day already briefed: silent, nothing written (decision record 28).
    # A dry run goes on to the end with that day's bar and writes only its own JSON.
    if not dry and str(expected) in livelog.briefed_dates(log):
        if retry and use_llm:  # the commentary follow-up of decision record 36
            fu = followup(log, out_dir, str(expected), env, generate, post, say, deliver)
            if fu is not None:
                return fu
        return {"status": "ALREADY_BRIEFED", "date": str(expected), "sent": False}
    try:
        with guard.live_session():
            attempts = []
            if fetch:  # refetch while the expected session's bar is missing (record 30)
                kw = {"get": getter} | ({"sleep": sleep} if sleep else {})
                complete = None  # files of the last fetch that had every expected bar
                for i in range(1 + len(D.REFETCH_WAITS)):
                    if i:
                        wait = D.REFETCH_WAITS[i - 1]
                        say(f"막대 없음·누락: {wait}초 뒤 다시 가져온다 ({D.HOSTS[1]})")
                        (sleep or time.sleep)(wait)
                    host = D.HOSTS[0] if i == 0 else D.HOSTS[1]
                    m = D.fetch(root, now_utc, host=host, **kw)
                    st = D.ticker_status(m, expected)
                    attempts.append({"attempt": i + 1, "host": host, "tickers": st})
                    say(f"Yahoo 시도 {i + 1} ({host}): {D.describe(st)}")
                    if all(x["has_expected"] for x in st.values()):
                        if not any(x["gaps"] for x in st.values()):
                            break
                        complete = _live_files(root)
                else:
                    # fetched again for a past gap, and the last answer lost today's bar
                    if complete and not all(x["has_expected"] for x in st.values()):
                        for path, data in complete.items():
                            path.write_bytes(data)
            frames, manifest = D.load(root)
            status = D.ticker_status(manifest, expected)
            ref = json.loads((root / D.REFERENCE).read_text(encoding="utf-8"))
            ov = D.overlap_check(frames["soxl"], ref)
            if not ov["ok"]:
                raise OverlapMismatch(f"live close differs from the development store: {ov}")
            as_of = frames["soxl"].index.max().date()
            scenarios, _ = load_scenarios(root / cfg["labels"]["scenarios_file"])
            if not dry:
                livelog.score_pending(log, frames["soxl"], scenarios)
                by_symbol = {D.SYMBOLS[k]: v for k, v in frames.items() if k in D.SYMBOLS}
                for x in livelog.check_fills(log, by_symbol, manifest):
                    say(f"보완 값 점검 {x['symbol']} {x['date']}: {x['relative_diff']}")
            dsha = D.data_sha256(manifest)
            briefed = livelog.briefed_dates(log)
            if not dry and str(as_of) in briefed:
                return {"status": "ALREADY_BRIEFED", "date": str(as_of), "sent": False}
            missing = [sym for sym, x in status.items() if not x["has_expected"]]
            if missing:  # a needed bar is really not there yet: SOXL or a message ticker
                lasts = ", ".join(f"{sym} {x['last']}" for sym, x in status.items())
                tries = f"{len(attempts)} fetches" if attempts else "no fetch"
                reason = (
                    f"no bar for {expected} yet in {', '.join(missing)} after {tries} "
                    f"(last bars: {lasts}; holiday or delay)"
                )
                write(
                    {
                        "kind": "no_data",
                        "date": str(expected),
                        "reason": reason,
                        "missing": missing,
                        "tickers": {sym: x["last"] for sym, x in status.items()},
                        "attempts": len(attempts),
                        "data_sha256": dsha,
                    }
                )
                return {
                    "status": "NO_DATA",
                    "reason": reason,
                    "missing": missing,
                    "fetch_attempts": attempts,
                    "sent": False,
                }
            alert = quant.alert(root, cfg, frames, as_of)
            alert["warnings"] += gap_warnings(status)
            h = alert["horizons"]["3d"]
            stage_before = h.get("status")
            alert["t7_barrier"] = quant.barrier(frames["soxl"], scenarios, as_of)
            table = nextday.load(root)
            ranks = quant.vol_ranks(cfg, frames, as_of)
            rank = quant.vol_rank(cfg, frames, as_of, ranks)
            nd = nextday.today(table, rank) if rank is not None else None
            if nd is not None:
                nd["recent"] = _recent_or_none(cfg, frames, ranks, scenarios, as_of, table)
            facts = quant.facts(cfg, frames, as_of, alert) if h.get("status") != "ABSTAIN" else {}
            if facts and nd:
                facts["next_day"] = next_day_facts(nd)
            if facts and alert["t7_barrier"]:
                facts["quant"]["barrier_up_pct"] = alert["t7_barrier"]["up_pct"]
                facts["quant"]["barrier_down_pct"] = alert["t7_barrier"]["down_pct"]
            arith = _arith_or_none(frames["soxl"], as_of)
            sw = _swing_or_none(cfg, frames["soxl"], as_of)
            bear = _bear_or_none(frames.get("qqq"), as_of)
            if h.get("status") != stage_before:
                raise AssertionError("the stage changed after the descriptive additions")
        llm_in = llminput.build(alert, facts, nd, arith, sw) if facts else None
        commentary = {"valid": False, "code": "disabled", "reason": "LLM disabled", "rounds": []}
        if use_llm and llm_in:
            kw = {"env": env} | ({"generate": generate} if generate else {})
            commentary = debate_for(llm_in).run(llm_in, **kw)
        stage = h.get("status")  # always the T7 value
        commentary = stage_checked(commentary, stage)
        text = message(alert, facts, nd, commentary, arith, sw, bear)
        rep = repetition.measure(
            commentary.get("summary") if commentary.get("valid") else None,
            repetition.recent_summaries(livelog.entries(log), log.parent / "briefs", str(as_of)),
        )
        out = {
            **alert,
            "mode": "dry-run" if dry else "send",
            "next_day": None
            if nd is None
            else {
                **nd,
                "table_sha256": nextday.TABLE_SHA256,
                "note": nextday.NOTE,
                "recent_note": nextday.RECENT_NOTE,
            },
            "ma20_arithmetic": ma20.record(arith),
            "swing_conditions": swing.record(sw),
            "bear_alert": BA.record(bear),
            "commentary": commentary,
            "facts": facts,
            "llm_input": llm_in,
            "fetch_attempts": attempts,
            "tickers": status,
            "repetition": rep,
            "message_chars": len(text),
            "overlap_check": ov,
            "data_manifest": manifest,
            "final_stage": stage,
            "message": text,
        }
        out_dir.mkdir(parents=True, exist_ok=True)
        jpath = out_dir / f"{as_of}.json"
        jpath.write_text(
            json.dumps(out, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8"
        )
        # deliver=False: everything of a send run (log, JSON, signal file) but the message; the
        # integrated daily report reads the JSON and sends one message for all sources
        sent = telegram.send(text, env=env, post=post) if send and deliver else None
        # decision record 38: the signal file; never overwritten on a failure or an UNKNOWN state
        if dry:  # a dry run never touches the published file
            sig = out_dir / "bear_rebound.json"
        else:
            sig = Path(signals_path) if signals_path else log.parent.parent / BA.SIGNAL_REL
        signal_written = BA.write_signal(sig, bear, now_utc.isoformat(timespec="seconds"))
        write(
            {
                "kind": "brief",
                "date": str(as_of),
                "data_sha256": dsha,
                "t7_raw_score": h.get("raw_score"),
                "stage": stage,
                "alert": TI.WARNING <= _code(stage),
                "vol_rank": None if nd is None else nd["vol_rank"],
                "quintile": None if nd is None else nd["quintile"],
                **_recent_log(nd),
                "filled": {
                    e["symbol"]: e["filled"]
                    for e in manifest["files"].values()
                    if (e.get("filled") or {}).get("source")
                }
                or None,
                "ma20_state": None if arith is None else arith["state"],
                "ma20_flip_days": None if arith is None else arith["flip_days"],
                **swing.log_fields(sw),
                **BA.log_fields(bear),
                "bear_signal_written": signal_written,
                "barrier_up_pct": (alert.get("t7_barrier") or {}).get("up_pct"),
                "barrier_down_pct": (alert.get("t7_barrier") or {}).get("down_pct"),
                "code_commit": code_commit(root),
                "message_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "commentary_valid": bool(commentary.get("valid")),
                "commentary_code": commentary.get("code"),
                "commentary_roles": commentary.get("role_valid"),
                # decision record 36: a 503 / timeout day gets one follow-up from the retry runs
                "commentary_pending": bool(use_llm and llm_in)
                and commentary.get("code") == "unavailable",
                "commentary_chars": commentary.get("chars"),
                **_gemini_log(commentary),
                "commentary_summary_text": commentary.get("summary")
                if commentary.get("valid")
                else None,
                "summary_similarity_mean": rep["mean"],
                "message_chars": len(text),
                "sent": bool(sent and sent.get("ok")),
                "delivery": "telegram" if deliver else "integrated_report",
            }
        )
        return {
            "status": "BRIEFED",
            "commentary_summary": commentary_summary(commentary, len(text), rep),
            "tickers_line": "티커별 마지막 날짜: "
            + ", ".join(f"{sym} {x['last']}" for sym, x in status.items())
            + (f" (Yahoo 시도 {len(attempts)}회)" if attempts else ""),
            "mode": out["mode"],
            "as_of": str(as_of),
            "stage": stage,
            "json": str(jpath),
            "signal_file": str(sig) if signal_written else None,
            "message": text,
            "sent": bool(sent and sent.get("ok")),
        }
    except Exception as e:  # noqa: BLE001 (logged masked, re-raised masked)
        err = secrets.safe(e, env)
        write({"kind": "error", "date": str(now_utc.date()), "error": str(err)[:500]})
        raise err from None


def _live_files(root: Path) -> dict[Path, bytes]:
    """The fetched files and their manifest, to put back as they were."""
    paths = [*(root / D.LIVE_DIR).glob("*.csv"), root / D.MANIFEST]
    return {p: p.read_bytes() for p in paths}


def gap_warnings(status: dict) -> list[str]:
    """One line per past session still without a price after every fetch (record 30 add. 3)."""
    days: dict[str, list[str]] = {}
    for sym, st in status.items():
        for day in st["gaps"]:
            days.setdefault(day, []).append(sym)
    return [
        f"{_md(day)} 가격 누락 ({', '.join(syms)}): 지표와 국면은 그날을 뺀 값"
        for day, syms in sorted(days.items())
    ]


def _md(day: str) -> str:
    return f"{day[5:7]}/{day[8:10]}"


def debate_for(llm_in: dict):
    """live-v13 when the input carries the swing group (decision record 37), else live-v12: a
    follow-up of a day recorded before v13, or a day whose swing conditions were undefined."""
    return DB13 if llm_in.get("swing") else DB


def stage_checked(commentary: dict, stage: str | None) -> dict:
    """Discard a commentary any passed reply of which states another stage (the stage is always
    the T7 value)."""
    if commentary.get("valid") and any(
        r.get("parsed", {}).get("stage") != STAGE_KO.get(stage)
        for r in commentary["rounds"]
        if not r.get("errors")
    ):
        return {
            "valid": False,
            "code": "rejected",
            "reason": "stage mismatch",
            "rounds": commentary["rounds"],
            "role_valid": {k: False for k in commentary.get("role_valid", {})},
            "calls": commentary.get("calls"),
            "truncated_calls": commentary.get("truncated_calls", 0),
            "gemini": commentary.get("gemini"),
        }
    return commentary


FOLLOWUP_HEAD = "[SOXL 브리핑 보충] {date} · AI 토론"


def followup_message(date: str, commentary: dict) -> str:
    text = "\n".join([FOLLOWUP_HEAD.format(date=date), "", *commentary_lines(commentary)])
    return text if len(text) <= telegram.MAX_CHARS else text[: telegram.MAX_CHARS - 1] + "…"


def followup(
    log,
    out_dir,
    date,
    env=None,
    generate=None,
    post=telegram.http_post,
    say=print,
    deliver=True,
):
    """The AI 토론 follow-up of a briefed session whose commentary was unavailable (decision
    record 36): the commentary alone, from that day's recorded LLM input, sent at most once.
    None when nothing is owed (then the caller reports ALREADY_BRIEFED), or when messages are
    not delivered from here (the integrated report does not use the commentary)."""
    if not deliver:
        return None
    brief = livelog.brief_of(log, date)
    if not brief or not brief.get("commentary_pending"):
        return None
    if livelog.followup_sent(log, date):
        say(f"AI 토론 보충: {date}은 이미 보냄")
        return {"status": "ALREADY_BRIEFED", "date": date, "sent": False, "followup": "sent"}
    jpath = Path(out_dir) / f"{date}.json"
    entry = {"kind": "commentary_followup", "date": date, "sent": False}
    try:
        day = json.loads(jpath.read_text(encoding="utf-8"))
        llm_in, stage = day["llm_input"], day["final_stage"]
    except (OSError, ValueError, KeyError):
        livelog.append(log, entry | {"valid": False, "code": "no_input", "reason": "no brief JSON"})
        return {"status": "FOLLOWUP_FAILED", "date": date, "sent": False, "reason": "no input"}
    kw = {"env": env} | ({"generate": generate} if generate else {})
    commentary = stage_checked(debate_for(llm_in).run(llm_in, **kw), stage)
    summary = commentary_summary(commentary)
    say(summary)
    Path(out_dir, f"{date}.followup.json").write_text(
        json.dumps({"date": date, "commentary": commentary}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )
    entry |= {
        "valid": bool(commentary.get("valid")),
        "code": commentary.get("code"),
        "reason": (commentary.get("reason") or "")[:300] or None,
        "commentary_roles": commentary.get("role_valid"),
        **_gemini_log(commentary),
    }
    if not commentary.get("valid"):  # quietly: nothing is sent
        livelog.append(log, entry)
        return {"status": "FOLLOWUP_FAILED", "date": date, "sent": False, "summary": summary}
    text = followup_message(date, commentary)
    try:
        sent = telegram.send(text, env=env, post=post)
    except telegram.TelegramError as e:
        livelog.append(log, entry | {"error": str(secrets.safe(e, env))[:300]})
        return {"status": "FOLLOWUP_FAILED", "date": date, "sent": False, "summary": summary}
    ok = bool(sent and sent.get("ok"))
    livelog.append(
        log, entry | {"sent": ok, "message_sha256": hashlib.sha256(text.encode()).hexdigest()}
    )
    return {
        "status": "FOLLOWUP_SENT" if ok else "FOLLOWUP_FAILED",
        "date": date,
        "sent": ok,
        "message": text,
        "summary": summary,
    }


def _recent_or_none(cfg, frames, ranks, scenarios, as_of, table) -> dict | None:
    """Descriptive only: a failure here leaves the line "계산 불가" and never stops the T7 brief;
    a guard refusal is not a failure and is raised."""
    try:
        return nextday.recent(
            frames["soxl"],
            ranks,
            scenarios,
            as_of,
            table["edges"],
            int(cfg["indicators"]["warmup_sessions"]),
        )
    except guard.LiveDataMisuse:
        raise
    except Exception:  # noqa: BLE001
        return None


def _arith_or_none(soxl, as_of) -> dict | None:
    """The 20-day line arithmetic of ``as_of`` (decision record 32). Descriptive: a failure leaves
    the line out and never stops the brief; a guard refusal is raised."""
    try:
        return ma20.compute(soxl.loc[soxl.index <= str(as_of), "close"])
    except guard.LiveDataMisuse:
        raise
    except Exception:  # noqa: BLE001
        return None


def _swing_or_none(cfg, soxl, as_of) -> dict | None:
    """The swing conditions of ``as_of`` (decision record 37). Descriptive: a failure leaves the
    line out and never stops the briefing."""
    try:
        ind = cfg.get("indicators") or {}
        return swing.compute(
            soxl.loc[soxl.index <= str(as_of)], ind.get("chart"), ind.get("warmup_sessions", 130)
        )
    except guard.LiveDataMisuse:
        raise
    except Exception:  # noqa: BLE001
        return None


def _bear_or_none(qqq, as_of) -> dict | None:
    """The bear alert for the session after ``as_of`` (decision record 38). Descriptive: a failure
    leaves the line out and the signal file untouched; a guard refusal is raised."""
    try:
        if qqq is None:
            return None
        return BA.compute(qqq, as_of)
    except guard.LiveDataMisuse:
        raise
    except Exception:  # noqa: BLE001
        return None


def _recent_log(nd: dict | None) -> dict:
    rc = (nd or {}).get("recent")
    if not rc:
        return {"recent_rows": None, "recent_window_rows": None}
    return {
        "recent_event_rate_pct": rc["event_rate_pct"],
        "recent_up_rate_pct": rc["up_rate_pct"],
        "recent_down_rate_pct": rc["down_rate_pct"],
        "recent_rows": rc["rows"],
        "recent_window_rows": rc["window_rows"],
        "recent_sample_short": rc["insufficient"],
    }


def _code(stage: str | None) -> int:
    inv = {v: k for k, v in TI.NAMES.items()}
    return inv.get(stage, TI.ABSTAIN)


def commentary_summary(c: dict, message_chars: int | None = None, rep: dict | None = None) -> str:
    """One stdout block: validity, per-role results, calls, truncations, lengths, reason."""
    roles = c.get("role_valid") or {}
    names = {
        **ROLE_KO,
        "answer": "답변",
        "summary": "요약",
        "cross_a": "비판(추세·국면→스윙)",
        "cross_b": "비판(스윙→추세·국면)",
        "answer_a": "답변(스윙)",
        "answer_b": "답변(추세·국면)",
        "conclusion": "결론",
    }
    excl = c.get("excluded") or {}
    parts = []
    for k, ok in roles.items():
        parts.append(f"{names.get(k, k)} {'통과' if ok else '제외'}")
        if not ok and k in excl:
            parts[-1] += f"({excl[k]['reason'][:120]})"
    state = "유효" + (" (일부 제외)" if c.get("partial") else "") if c.get("valid") else "버림"
    calls = c.get("calls", len(c.get("rounds", [])))
    lines = [
        f"해설 검증: {state} · 코드 {c.get('code') or '-'} · 호출 {calls}회"
        f" · 잘림 {c.get('truncated_calls', 0)}회",
        "역할: " + (" / ".join(parts) if parts else "없음"),
    ]
    if message_chars is not None:
        lines.append(f"길이: 해설 {c.get('chars') or 0}자 · 메시지 전체 {message_chars}자")
    if rep and rep.get("mean") is not None:
        lines.append(f"반복(최근 요약과 유사도): 평균 {rep['mean']} · 최대 {rep['max']}")
    if c.get("reason"):
        lines.append(f"사유: {c['reason']}")
    g = c.get("gemini")
    if g:
        lines.append(
            f"Gemini: 요청 {g['requests']}회 · 429 {g['rate_limited']}회"
            f" · 503 {g.get('busy', 0)}회 · 시간 초과 {g.get('timeouts', 0)}회"
            f" · 대기 {g['waited_s']}초 · 호출 간격 {g['min_interval_s']}초"
        )
        lines.append(models_text(c))
        if g.get("errors"):
            lines.append("Gemini 마지막 오류: " + gemini_error_text(g["errors"][-1]))
    return "\n".join(lines)


def models_used(c: dict) -> list[str]:
    """The models the rounds ran on, in order of first use (decision record 36)."""
    out = []
    for r in c.get("rounds") or []:
        m = (r.get("usage") or {}).get("model")
        if m and m not in out:
            out.append(m)
    return out


def models_text(c: dict) -> str:
    g = c.get("gemini") or {}
    used = models_used(c)
    text = f"Gemini 모델: 주 {g.get('primary_model')} · 예비 {g.get('fallback_model') or '없음'}"
    text += f" · 쓴 모델 {', '.join(used) if used else '없음'}"
    sw = g.get("fallback_used")
    if sw:
        text += f" · 예비로 전환(요청 {sw['at_request']}부터: {sw['reason']})"
    return text


def gemini_error_text(d: dict) -> str:
    """One error diagnosis (decision record 34); a field the body did not carry reads 없음."""

    def v(x):
        return "없음" if x in (None, "", []) else x

    if "timeout_s" in d:  # decision record 36: no reply within the call's time limit
        return f"응답 시간 초과 ({d['timeout_s']}초) · 모델 {v(d.get('model'))}"
    quota = ", ".join(f"{v(q['quota_id'])}/{v(q['quota_metric'])}" for q in d.get("quota") or [])
    return (
        f"HTTP {d['http_status']} · code {v(d.get('code'))} · status {v(d.get('status'))}"
        f" · quotaId/quotaMetric {v(quota)} · retryDelay {v(d.get('retry_delay'))}"
        f" · message {v(d.get('message'))} · 모델 {v(d.get('model'))}"
    )


def _gemini_log(c: dict) -> dict:
    g = c.get("gemini") or {}
    return {
        "gemini_requests": g.get("requests"),
        "gemini_429": g.get("rate_limited"),
        "gemini_wait_s": g.get("waited_s"),
        "gemini_503": g.get("busy"),
        "gemini_timeouts": g.get("timeouts"),
        "gemini_models": models_used(c) or None,
        "gemini_fallback": (g.get("fallback_used") or {}).get("to"),
    }


def failure_hint(exc: BaseException) -> str | None:
    """A Korean cause hint for a Telegram refusal (403 / 400), or None."""
    return telegram.hint_from_text(str(exc))


def print_failure_hint(exc: BaseException, out=None) -> str | None:
    """Print the hint as a GitHub Actions error annotation (the message is already masked)."""
    import sys

    h = failure_hint(exc)
    if h:
        print(f"::error title=텔레그램 전송 실패::{h} ({exc})", file=out or sys.stdout)
    return h


def notify_failure(run_url_hint: str, env=None, post=telegram.http_post) -> dict:
    """A short failure notice without secrets or tracebacks."""
    text = secrets.mask(f"[SOXL 브리핑 실패] 워크플로 실행이 실패했습니다. {run_url_hint}", env)
    return telegram.send(text[:300], env=env, post=post)
