"""The SOXL briefing's numbers for the integrated card, read from the ``live-log`` branch.

The live-brief workflow computes and logs them; nothing is recomputed or reinterpreted here.
The alert model failed its final evaluation (README) and its bar is wide (about +/-54% in three
sessions in December 2026), so its quiet state is not shown at all; only a warning is, as
reference. The next-day frequency is shown instead and never counted as calm or alarm.
``signals`` gives no combined score, only each signal's own state.
"""

from __future__ import annotations

import json
import subprocess

STAGES = {  # soxl_alert stage: (Korean, tone)
    "NORMAL": ("정상", "ref"),
    "WATCH": ("관찰", "ref"),
    "WARNING": ("경고", "watch"),
    "HIGH ALERT": ("고경보", "watch"),
    "ABSTAIN": ("판단 보류", "none"),
}
LEVEL_TONE = {"완화": "ok", "주의": "watch", "경계": "alarm", "위험": "alarm", "보류": "none"}
CLOSES = 10


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def brief_dates(ref: str, git=_git) -> list[str]:
    names = git("ls-tree", "--name-only", ref, "live/briefs/").split()
    stems = [n.rsplit("/", 1)[-1].removesuffix(".json") for n in names]
    return sorted(s for s in stems if "." not in s)  # drops <date>.followup


def compact(day: dict) -> dict:
    tech = (day.get("facts") or {}).get("technical") or {}
    nd = day.get("next_day") or {}
    bear = day.get("bear_alert") or {}
    ma = day.get("ma20_arithmetic") or {}
    sw = day.get("swing_conditions") or {}
    barrier = day.get("t7_barrier") or {}
    return {
        "as_of": day["as_of"],
        "stage": day.get("final_stage") or "ABSTAIN",
        "barrier_pct": barrier.get("up_pct"),
        "technical": tech,
        "regime": day.get("regime") or {},
        "next_day": {
            "past": nd.get("event_rate_pct"),
            "recent": (nd.get("recent") or {}).get("event_rate_pct"),
            "recent_up": (nd.get("recent") or {}).get("up_rate_pct"),
            "recent_down": (nd.get("recent") or {}).get("down_rate_pct"),
        },
        "ma20": {k: ma.get(k) for k in ("state", "direction", "flip_days")},
        "swing": {"count": sw.get("count"), "sma60_distance_pct": sw.get("sma60_distance_pct")},
        "bear": {
            "state": bear.get("state") or "UNKNOWN",
            "margin_pct": bear.get("margin_pct"),
            "since": bear.get("since"),
        },
        "message": day.get("message", ""),
    }


def load(ref: str, session: str, git=_git) -> dict:
    """The latest briefing up to ``session``, with recent closes; ``stale`` if it is older."""
    dates = [d for d in brief_dates(ref, git) if d <= session]
    if not dates:
        raise RuntimeError(f"no SOXL briefing on {ref} up to {session}")
    days = [json.loads(git("show", f"{ref}:live/briefs/{d}.json")) for d in dates[-CLOSES:]]
    out = compact(days[-1])
    techs = [(d["as_of"], (d.get("facts") or {}).get("technical") or {}) for d in days]
    out["closes"] = [
        (d, t["close"], t["e_lower"], t["e_upper"])
        for d, t in techs
        if all(t.get(k) is not None for k in ("close", "e_lower", "e_upper"))
    ]
    out["stale"] = out["as_of"] != session
    return out


def signals(level: str, s: dict | None) -> list[dict]:
    """Four independent signals: name, value, detail and tone (ok / watch / alarm / ref / none)."""
    out = [
        {
            "name": "미국 시장 위험",
            "value": level,
            "detail": "신용 · VIX · 추세 종합",
            "tone": LEVEL_TONE.get(level, "none"),
        }
    ]
    if not s:
        return out + [
            {"name": n, "value": "자료 없음", "detail": "SOXL 브리핑 누락", "tone": "none"}
            for n in ("다음 날 ±5% 이상", "하락장 경고", "SOXL 20일선")
        ]
    recent = s["next_day"]["recent"]
    out.append(
        {
            "name": "다음 날 ±5% 이상",
            "value": f"{recent}%" if recent is not None else "자료 없음",
            "detail": "비슷한 날의 최근 3년 빈도" if recent is not None else "계산 자료 부족",
            "tone": "ref" if recent is not None else "none",
        }
    )
    st = s["bear"]["state"]
    m = s["bear"]["margin_pct"]
    out.append(
        {
            "name": "하락장 경고",
            "value": {"ON": "켜짐", "OFF": "꺼짐"}.get(st, "확인 불가"),
            "detail": f"QQQ가 기준선보다 {abs(m) * 100:.1f}% {'위' if m >= 0 else '아래'}"
            if m is not None
            else "QQQ 기준선 확인 불가",
            "tone": {"ON": "alarm", "OFF": "ok"}.get(st, "none"),
        }
    )
    ma = s["ma20"]
    flip = ma.get("flip_days")
    out.append(
        {
            "name": "SOXL 20일선",
            "value": ma.get("direction") or "확인 불가",
            "detail": f"가격 유지 시 {flip}일 뒤 전환" if flip else "10일 안 전환 없음",
            "tone": {1: "ok", -1: "watch"}.get(ma.get("state"), "none"),
        }
    )
    if not ma.get("direction"):
        out[-1]["detail"] = "계산 자료 부족"
    return out


def model_warning(s: dict | None) -> str | None:
    """The research alert model is shown only when it fires: its quiet state says little."""
    if not s or STAGES.get(s["stage"], STAGES["ABSTAIN"])[1] != "watch":
        return None
    b = s["barrier_pct"]
    span = f"3거래일 ±{b:.0f}%" if b else "3거래일"
    return f"연구용 큰 변동 모델이 '{STAGES[s['stage']][0]}'를 냈어 ({span} 기준, 참고용)."


def agreement(sig: list[dict]) -> str:
    """One sentence on whether the signals point the same way (counts only, no score;
    reference-only signals are left out)."""
    sig = [x for x in sig if x["tone"] != "ref"]
    n = {t: sum(1 for x in sig if x["tone"] == t) for t in ("ok", "watch", "alarm", "none")}
    if n["none"]:
        tail = f" 자료가 없는 신호가 {n['none']}개라 덜 믿을 만해."
    else:
        tail = ""
    if n["alarm"] and n["ok"]:
        head = f"신호 {len(sig)}개 중 {n['alarm']}개가 경고, {n['ok']}개가 안정이라 서로 엇갈려."
    elif n["alarm"]:
        head = f"신호 {len(sig)}개 중 {n['alarm']}개가 경고야. 안정 신호는 없어."
    elif n["watch"]:
        head = f"경고는 없고 {n['watch']}개가 주의, {n['ok']}개가 안정이야."
    elif n["ok"]:
        head = f"확인된 {n['ok']}개 신호가 모두 안정이야."
    else:
        head = "확인된 신호가 없어."
    return head + tail
