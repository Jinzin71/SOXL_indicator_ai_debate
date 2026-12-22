"""Live briefing (decision record 23): secret masking, the LLM stage lock, the live-data guard,
the frozen-card reproduction, holidays, and mocked Yahoo / Gemini / Telegram responses. No network:
every transport is replaced by a fake."""

import copy
import datetime as dt
import json
import re
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from conftest import ROOT

from soxl_alert.config import load_config
from soxl_alert.data import calendar as cal
from soxl_alert.live import brief as LB
from soxl_alert.live import data as D
from soxl_alert.live import debate as DB
from soxl_alert.live import gemini, guard, livelog, nextday, secrets, telegram
from soxl_alert.live.params import CARD, PARAMS, FrozenT7

ENV = {
    "GEMINI_API_KEY": "AIzaFAKEKEY1234567890",
    "TELEGRAM_BOT_TOKEN": "123456:FAKE-TOKEN-abcdef",
    "TELEGRAM_CHAT_ID": "987654321",
}
NOW = dt.datetime(2026, 11, 6, 22, 30, tzinfo=dt.UTC)  # Friday after the close


# ----------------------------------------------------------------------------- mock market
def chart_payload(dates, close, volume, adj_factor=1.0, tz="America/New_York") -> bytes:
    ts = [int(dt.datetime.combine(d, dt.time(9, 30), dt.UTC).timestamp()) + 5 * 3600 for d in dates]
    c = np.asarray(close, float)
    return json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "exchangeTimezoneName": tz,
                            "regularMarketTime": ts[-1] + 6 * 3600 + 1800 if ts else None,
                        },
                        "timestamp": ts,
                        "indicators": {
                            "quote": [
                                {
                                    "open": (c * 0.995).tolist(),
                                    "high": (c * 1.03).tolist(),
                                    "low": (c * 0.97).tolist(),
                                    "close": c.tolist(),
                                    "volume": np.asarray(volume, float).tolist(),
                                }
                            ],
                            "adjclose": [{"adjclose": (c * adj_factor).tolist()}],
                        },
                    }
                ],
                "error": None,
            }
        }
    ).encode()


def mock_market(last=dt.date(2026, 11, 6), n=1200, seed=7):
    """One fixed price path on 2019-01-02..2026-11-30, cut at ``last`` (so a later fetch sees
    the same values on the same dates, as real data would)."""
    all_dates = [d.date() for d in cal.sessions(dt.date(2019, 1, 2), dt.date(2026, 11, 30))]
    rng = np.random.default_rng(seed)
    keep = [i for i, d in enumerate(all_dates) if d <= last][-n:]
    out = {}
    for i, (k, sym) in enumerate(D.SYMBOLS.items()):
        vol = 0.045 if k == "soxl" else 0.012
        c = 40 * np.exp(np.cumsum(rng.normal(0.0004, vol, len(all_dates))))
        if k == "vix":
            t = np.arange(len(all_dates))
            c = 18 + 4 * np.abs(np.sin(t / 40)) + rng.normal(0, 0.5, len(all_dates))
        v = rng.lognormal(17, 0.35, len(all_dates)) * (1 + i)
        out[sym] = ([all_dates[i] for i in keep], c[keep], v[keep])
    return out


def getter_for(market):
    def get(url, timeout=30.0):
        sym = url.split("/chart/")[1].split("?")[0].replace("%5E", "^")
        dates, c, v = market[sym]
        return chart_payload(dates, c, v, adj_factor=0.98 if sym == "SOXL" else 1.0)

    return get


@pytest.fixture
def root(tmp_path):
    """A temporary project: the real card, parameters, config and label scenarios, and a
    reference file consistent with the mock market (the real one lists real closes)."""
    r = tmp_path / "proj"
    for rel in (CARD, PARAMS, nextday.TABLE, Path("config/label_scenarios.yaml")):
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, r / rel)
    m = mock_market()
    dates, c, _ = m["SOXL"]
    ref = {"close_raw": {str(d): float(x) for d, x in zip(dates[-70:-10], c[-70:-10], strict=True)}}
    (r / D.REFERENCE).write_text(json.dumps(ref))
    return r


@pytest.fixture
def cfg():
    return copy.deepcopy(load_config())


# ----------------------------------------------------------------------------- secrets
def test_mask_removes_every_secret_and_the_telegram_url_form():
    s = f"key={ENV['GEMINI_API_KEY']} url=https://api.telegram.org/bot{ENV['TELEGRAM_BOT_TOKEN']}/x"
    s += f" chat={ENV['TELEGRAM_CHAT_ID']}"
    m = secrets.mask(s, ENV)
    assert all(v not in m for v in ENV.values()) and "/bot***/" in m
    assert secrets.mask("https://api.telegram.org/botANYTHING/sendMessage", {}) == (
        "https://api.telegram.org/bot***/sendMessage"
    )


def test_telegram_and_gemini_errors_are_masked():
    def boom(url, body, headers, timeout):
        raise OSError(f"failed {url} {headers} {body.decode()}")

    with pytest.raises(telegram.TelegramError) as e:
        telegram.send("hi", env=ENV, post=boom)
    assert all(v not in str(e.value) for v in ENV.values())
    with pytest.raises(gemini.GeminiUnavailable) as e2:
        gemini.generate("p", 10, env=ENV, post=boom, sleep=lambda s: None)
    assert all(v not in str(e2.value) for v in ENV.values())


def test_only_the_three_named_secrets_exist():
    with pytest.raises(ValueError):
        secrets.get("OPENAI_API_KEY", {"OPENAI_API_KEY": "x"})
    with pytest.raises(secrets.MissingSecret):
        secrets.get("GEMINI_API_KEY", {})


def test_no_secret_value_in_source_or_workflow():
    for p in [
        *(ROOT / "src" / "soxl_alert" / "live").glob("*.py"),
        *(ROOT / ".github").rglob("*.yml"),
    ]:
        t = p.read_text(encoding="utf-8")
        assert "AIza" not in t and "bot" + "123" not in t, p


# ----------------------------------------------------------------------------- live guard
def test_live_session_refuses_every_training_path(cfg):
    from soxl_alert.alerting import tiers
    from soxl_alert.features.dataset import build_dataset
    from soxl_alert.models.baselines import LogReg
    from soxl_alert.optimize.calibration import Calibrator

    X = pd.DataFrame({"a": [0.0, 1.0, 2.0, 3.0]})
    y = np.array([0, 1, 0, 1])
    with guard.live_session():
        for call in (
            lambda: LogReg(columns=("a",)).fit(X, y),
            lambda: Calibrator("platt").fit(np.array([0.1, 0.9]), np.array([0, 1])),
            lambda: tiers.threshold([0.1, 0.2, 0.3], 0.15),
            lambda: build_dataset(cfg),
        ):
            with pytest.raises(guard.LiveDataMisuse):
                call()
    with pytest.raises(guard.LiveDataMisuse):  # live-marked data outside a session
        LogReg(columns=("a",)).fit(guard.mark_live(X.copy()), y)
    LogReg(columns=("a",)).fit(X, y)  # research data are unaffected


def test_research_loader_never_reads_data_live(tmp_path):
    from soxl_alert.data.loader import load_source

    (tmp_path / "data").mkdir()
    (tmp_path / "data/manifest.yaml").write_text(
        "sources:\n  x: {kind: csv, path: data/live/soxl.csv, columns: [date, close]}\n"
    )
    with pytest.raises(guard.LiveDataMisuse):
        load_source(tmp_path / "data/manifest.yaml", "x", tmp_path)


# ----------------------------------------------------------------------------- frozen card
def test_exported_parameters_reproduce_the_card_fingerprint():
    m = FrozenT7.load(ROOT)  # raises unless the stored rows give the card's SHA-256
    assert m.columns == json.loads((ROOT / CARD).read_text())["features"]


@pytest.mark.skipif(
    not (ROOT / "data" / "store_manifest.json").exists()
    or not (ROOT / "data" / "store_manifest_oos.json").exists(),
    reason="stores not available",
)
@pytest.mark.needs_raw_data
def test_frozen_card_reproduces_the_2024_2026_backtest(cfg):
    """Reproduction only (not new evidence): 710 rows, 60 alerts, 26 hits as in the S2 report."""
    from soxl_alert.develop import wf
    from soxl_alert.features.dataset import build_dataset
    from soxl_alert.optimize.targets import Target

    cfg["research"]["oos_evaluated"] = True
    ds = build_dataset(cfg, ROOT, last_bar=dt.date(2026, 11, 3))
    rows = wf.study_rows(ds, Target("T7", "barrier_vol", 3, "any"), dt.date(2026, 11, 3), 130)
    m = rows.index >= "2024-01-01"
    card = json.loads((ROOT / CARD).read_text())
    s = FrozenT7.load(ROOT).predict_proba(ds.features.loc[rows.index[m]])
    a = s >= card["thresholds"]["model"]["warning"]
    y = rows.y[m]
    assert (int(m.sum()), int(a.sum()), int((a & (y == 1)).sum())) == (710, 60, 26)
    assert round(a.mean(), 3) == 0.085 and round((a & (y == 1)).sum() / a.sum(), 3) == 0.433


# ----------------------------------------------------------------------------- data
def test_parse_chart_adjusts_ohlc_and_keeps_the_traded_close():
    d = [dt.date(2026, 11, 5), dt.date(2026, 11, 6)]
    df = D.parse_chart(chart_payload(d, [10.0, 11.0], [1, 2], adj_factor=0.9))
    assert list(df.index.date) == d
    assert df["close"].tolist() == pytest.approx([9.0, 9.9]) and df["close_raw"].tolist() == [
        10.0,
        11.0,
    ]


def test_last_final_session_handles_close_holiday_and_weekend():
    assert D.last_final_session(dt.datetime(2026, 11, 6, 22, 30, tzinfo=dt.UTC)) == dt.date(
        2026, 11, 6
    )
    assert D.last_final_session(dt.datetime(2026, 11, 6, 20, 0, tzinfo=dt.UTC)) == dt.date(
        2026, 11, 5
    )  # 15:00 ET, before the close
    assert D.last_final_session(dt.datetime(2026, 11, 26, 22, 30, tzinfo=dt.UTC)) == dt.date(
        2026, 11, 25
    )  # Thanksgiving
    assert D.last_final_session(dt.datetime(2026, 11, 8, 22, 30, tzinfo=dt.UTC)) == dt.date(
        2026, 11, 6
    )  # Sunday


def test_fetch_writes_a_manifest_and_load_checks_it(root):
    m = D.fetch(root, NOW, get=getter_for(mock_market()))
    e = m["files"]["soxl.csv"]
    assert e["last"] == "2026-11-06" and len(e["sha256"]) == 64 and "adjusted" in e["adjustment"]
    frames, _ = D.load(root)
    assert guard.is_live(frames["soxl"])
    (root / D.LIVE_DIR / "soxl.csv").write_text("tampered")
    with pytest.raises(D.LiveDataError):
        D.load(root)


# ----------------------------------------------------------------------------- the briefing
def ok_post(sent):
    def post(url, body, headers, timeout):
        sent.append(json.loads(body))
        return json.dumps({"ok": True, "result": {"message_id": len(sent)}}).encode()

    return post


def run(root, cfg, now=NOW, market=None, **kw):
    kw.setdefault("use_llm", False)
    kw.setdefault("sleep", lambda s: None)  # no real waiting between refetches in tests
    kw.setdefault("say", lambda *a: None)
    getter = kw.pop("getter", None) or getter_for(market or mock_market())
    return LB.run(root, cfg, now, env=ENV, getter=getter, **kw)


def v12_route(monkeypatch):
    """These tests script live-v12 replies; the live-v13 path (decision record 37) has its own
    pipeline test in test_live_v13."""
    monkeypatch.setattr(LB, "debate_for", lambda llm_in: LB.DB)


def kinds(root):
    return [e["kind"] for e in livelog.entries(root / livelog.REL)]


# ----------------------------------------------------------------------------- message format
def test_dry_run_writes_no_live_log_and_uses_the_new_format(root, cfg, monkeypatch):
    v12_route(monkeypatch)
    res = run(root, cfg, use_llm=True, generate=echo_llm)
    assert res["status"] == "BRIEFED" and res["mode"] == "dry-run" and not res["sent"]
    assert not (root / livelog.REL).exists()  # nothing written to the live log
    assert Path(res["json"]).parent == root / "live" / "dryrun"
    out = json.loads(Path(res["json"]).read_text())
    msg = res["message"]
    assert msg.startswith("[SOXL 브리핑] 2026-11-06 (미국 종가 기준)")
    assert "3일 내 큰 변동 경보: " in msg and "다음 거래일 ±5% 이상: 같은 변동성 구간 과거 " in msg
    assert "AI 토론" in msg and "- 기술: " in msg and "요약: " in msg
    for gone in (
        "T7 원점수",
        "알아 둘 점",
        "관찰 ≥",
        "high_vol",
        "low_vol",
        "mid_vol",
        "uptrend",
        "downtrend",
        "확률은 보정되지 않았다",
        "방향을 맞히는 근거",
    ):
        assert gone not in msg
    assert re.search(r"VIX [\d.]+ \(1년 순위 \d+%\)", msg)
    assert out["fixed_notes"] and out["next_day"]["note"] == nextday.NOTE
    assert out["thresholds"]["warning"] > 0 and out["horizons"]["3d"]["raw_score"] is not None
    assert out["final_stage"] == out["horizons"]["3d"]["status"] and out["commentary"]["valid"]
    assert len(msg) <= 4000


def test_regime_and_stage_words_are_all_translated():
    assert set(LB.VOL_KO) == {"low_vol", "mid_vol", "high_vol", "unknown"}
    assert set(LB.TREND_KO) == {"uptrend", "downtrend", "unknown"}
    from soxl_alert.alerting import tiers

    assert set(LB.STAGE_KO) == set(tiers.NAMES.values())


def test_abstain_and_missing_commentary_lines():
    alert = {
        "as_of": "2026-11-06",
        "horizons": {"3d": {"status": "ABSTAIN", "reason": "x"}},
        "regime": None,
    }
    msg = LB.message(alert, {}, None, {"valid": False, "code": "unavailable"})
    assert "3일 내 큰 변동 경보: 판단 보류 (x)" in msg
    assert msg.splitlines()[-2:] == [LB.TITLE, "없음 (LLM 호출 실패)"]


# ----------------------------------------------------------------------------- next-day table
def test_next_day_table_is_pinned_and_from_2010_2023_only():
    t = nextday.load(ROOT)
    assert t["period"]["last"] < "2024-01-02" and len(t["edges"]) == 4 and len(t["table"]) == 5
    assert sum(r["rows"] for r in t["table"]) == t["period"]["rows"]
    assert "close_fixed, 1, any" in t["target"] and "rv_20_rank_252" in t["rank"]
    assert [nextday.quintile(v, t["edges"]) for v in (0.0, t["edges"][0], 0.99)] == [1, 1, 5]


def test_tampered_table_is_refused(root):
    p = root / nextday.TABLE
    p.write_text(p.read_text().replace('"rows"', '"rows" ', 1))
    with pytest.raises(nextday.TableMismatch):
        nextday.load(root)


# ----------------------------------------------------------------------------- LLM lock
def scenarios(root, cfg):
    from soxl_alert.features.dataset import load_scenarios

    return load_scenarios(root / cfg["labels"]["scenarios_file"])[0]


def facts_of(root, cfg):
    """The live-v5 LLM input of the mock 2026-11-06 session (``llminput.build``)."""
    from soxl_alert.live import llminput, quant

    run(root, cfg)
    frames, _ = D.load(root)
    as_of = dt.date(2026, 11, 6)
    with guard.live_session():
        alert = quant.alert(root, cfg, frames, as_of)
        facts = quant.facts(cfg, frames, as_of, alert)
        table = nextday.load(root)
        ranks = quant.vol_ranks(cfg, frames, as_of)
        nd = nextday.today(table, quant.vol_rank(cfg, frames, as_of, ranks))
        nd["recent"] = nextday.recent(
            frames["soxl"], ranks, scenarios(root, cfg), as_of, table["edges"], 130
        )
        alert["t7_barrier"] = quant.barrier(frames["soxl"], scenarios(root, cfg), as_of)
    return llminput.build(alert, facts, nd)


def kind_of(p):
    """Which round a live-v5 prompt asks for, and the role."""
    if "역할: 요약자" in p:
        return "summary", "summary"
    if "역할: 비판자" in p:
        return "critic", "critic"
    role = next(
        r
        for r, m in (
            ("technical", "역할: 기술 분석가"),
            ("quant", "역할: 퀀트 분석가"),
            ("regime", "역할: 국면 분석가"),
        )
        if m in p
    )
    return ("answer" if "위 비판은 너의 의견에 대한 것이다" in p else "opinion"), role


def stage_of(p):
    return re.search(r'"stage": "([^"]+)"', p.split("입력 JSON:")[1]).group(1)


def first_target(p):
    """The first opinion listed in a critique prompt's debate (기술, 퀀트 or 국면)."""
    m = re.search(r"\n- (기술|퀀트|국면): ", p.split("토론:")[-1])
    return m.group(1) if m else "기술"


def reply(stage, text, target=None):
    d = {"stage": stage, "opinion": text}
    if target:
        d["target"] = target
    return json.dumps(d, ensure_ascii=False), {}


# Default replies that keep the live-v6 rules (decision record 33): a critique gives a reason, a
# summary names a conditional watch point.
DEFAULT_REPLY = {
    # live-v7 (decision record 33 addendum 2): the regime opinion rests on market context
    "regime": "국면과 VIX 수준으로 보면 시장 전체보다 반도체 쪽 흔들림이 큰 상태로 봅니다.",
    "critic": "그 통상 해석은 오늘 맥락에서 약할 수 있다.",
    "summary": "오늘 상태를 정리한다. E밴드 하단을 되찾는지 본다.",
    # live-v10 (decision record 35 addendum 2): an answer names an item the critique did not
    "answer": "VIX 수준도 함께 보면 그 지적을 받아들인다.",
}


def role_llm(answers=None):
    """Fake model answering by round. ``answers[key]`` (key: technical / quant / regime /
    critic / answer / summary) is a list of replies used in turn (the last repeats); a reply is a
    text, a (target, text) pair for the critic, or a raw JSON string. Default: short valid text."""
    answers = answers or {}
    count = {}

    def gen(p, n, env=None):
        kind, role = kind_of(p)
        key = role if kind == "opinion" else kind
        i = count.get(key, 0)
        count[key] = i + 1
        ans = answers.get(key, [DEFAULT_REPLY.get(key, "입력 숫자로만 말한다.")])
        a = ans[min(i, len(ans) - 1)]
        if isinstance(a, str) and a.startswith("{"):
            return a, {"finish_reason": "STOP"}
        target = None
        if kind == "critic":
            target, a = a if isinstance(a, tuple) else (first_target(p), a)
        return reply(stage_of(p), a, target)

    return gen


echo_llm = role_llm()


def test_final_stage_is_t7_even_when_commentary_is_discarded(root, cfg):
    facts = facts_of(root, cfg)
    stage_ko = facts["stage"]
    other = "관찰" if stage_ko != "관찰" else "경고"
    res = run(
        root,
        cfg,
        fetch=False,
        use_llm=True,
        generate=lambda p, n, env=None: reply(other, "단계를 올려야 한다."),
    )
    out = json.loads(Path(res["json"]).read_text())
    assert LB.STAGE_KO[out["final_stage"]] == stage_ko and not out["commentary"]["valid"]
    assert out["commentary"]["reason"] and f"{LB.TITLE}\n없음 (" in res["message"]
    assert "단계를 올려야" not in res["message"]


def test_gemini_failure_retries_once_then_numbers_only(root, cfg):
    calls = []

    def flaky(url, body, headers, timeout):
        calls.append(1)
        raise TimeoutError("timed out")

    with pytest.raises(gemini.GeminiUnavailable):
        gemini.generate("p", 10, env=ENV, post=flaky, sleep=lambda s: None)
    # decision record 36: a timeout waits 15 / 30 / 60 s like a 503 (4 tries), then the fallback
    # model gets the same 4 tries before the call gives up
    assert len(calls) == 8
    res = run(
        root,
        cfg,
        use_llm=True,
        generate=lambda p, n, env=None: gemini.generate(
            p, n, env=env, post=flaky, sleep=lambda s: None
        ),
    )
    assert res["status"] == "BRIEFED" and "없음 (LLM 호출 실패)" in res["message"]


# ----------------------------------------------------------------------------- send, retry, log
def test_dry_run_then_send_on_the_same_day(root, cfg):
    run(root, cfg)
    sent = []
    res = run(root, cfg, send=True, post=ok_post(sent))
    assert res["status"] == "BRIEFED" and res["sent"] and len(sent) == 1
    assert sent[0]["chat_id"] == ENV["TELEGRAM_CHAT_ID"]
    line = livelog.entries(root / livelog.REL)[-1]
    assert line["kind"] == "brief" and line["sent"] and len(line["message_sha256"]) == 64
    assert line["quintile"] in range(1, 6) and line["stage"] == res["stage"]


def test_retry_run_is_silent_after_a_brief_and_never_sends_twice(root, cfg):
    sent = []
    run(root, cfg, send=True, post=ok_post(sent))
    before = (root / livelog.REL).read_text()
    retry = dt.datetime(2026, 11, 7, 0, 30, tzinfo=dt.UTC)  # Saturday 00:30 UTC = Fri 20:30 ET
    res = run(root, cfg, now=retry, send=True, retry=True, post=ok_post(sent))
    assert res["status"] == "ALREADY_BRIEFED" and len(sent) == 1
    assert (root / livelog.REL).read_text() == before  # nothing written


def test_retry_run_briefs_after_a_delayed_first_run(root, cfg):
    sent = []
    late = mock_market(last=dt.date(2026, 11, 5))
    assert run(root, cfg, send=True, market=late, post=ok_post(sent))["status"] == "NO_DATA"
    retry = dt.datetime(2026, 11, 7, 0, 30, tzinfo=dt.UTC)
    res = run(root, cfg, now=retry, send=True, retry=True, post=ok_post(sent))
    assert res["status"] == "BRIEFED" and len(sent) == 1
    assert kinds(root).count("brief") == 1 and kinds(root).count("no_data") == 1


def test_a_briefed_day_ends_already_briefed_and_writes_no_no_data_line(root, cfg):
    sent = []
    run(root, cfg, send=True, post=ok_post(sent))
    before = (root / livelog.REL).read_bytes()
    sat = dt.datetime(2026, 11, 7, 22, 30, tzinfo=dt.UTC)  # Saturday: same latest bar
    for now in (NOW + dt.timedelta(hours=1), sat):  # manual send again, weekend send
        r = run(root, cfg, now=now, send=True, post=ok_post(sent))
        assert r == {"status": "ALREADY_BRIEFED", "date": "2026-11-06", "sent": False}
    assert len(sent) == 1 and (root / livelog.REL).read_bytes() == before
    assert kinds(root).count("no_data") == 0


def test_a_real_delay_is_no_data(root, cfg):
    late = mock_market(last=dt.date(2026, 11, 5))  # Friday's bar not there yet
    r = run(root, cfg, send=True, market=late, post=ok_post([]))
    assert r["status"] == "NO_DATA" and "2026-11-06" in r["reason"]
    assert kinds(root) == ["no_data"]


def test_yahoo_retries_429_and_5xx_with_exponential_wait_only(root):
    import urllib.error

    waits, calls = [], []

    def make(codes):
        def get(url, timeout=30.0):
            calls.append(url)
            if codes:
                code = codes.pop(0)
                raise urllib.error.HTTPError(url, code, "x", {}, None)
            return b"ok"

        return get

    assert D.get_with_retry("u", make([429, 503]), waits.append) == b"ok" and waits == [2, 4]
    with pytest.raises(urllib.error.HTTPError):
        D.get_with_retry("u", make([404]), waits.append)  # not retried
    waits.clear()
    with pytest.raises(urllib.error.HTTPError):
        D.get_with_retry("u", make([500, 502, 503, 504]), waits.append)
    assert waits == [2, 4, 8]  # three retries at most
    assert D.USER_AGENT.startswith("soxl-alert/")


def test_overlap_mismatch_stops_with_a_masked_error(root, cfg):
    ref = json.loads((root / D.REFERENCE).read_text())
    k = sorted(ref["close_raw"])[0]
    ref["close_raw"][k] *= 1.02
    (root / D.REFERENCE).write_text(json.dumps(ref))
    with pytest.raises(secrets.SafeError, match="differs from the development store"):
        run(root, cfg, send=True, post=ok_post([]))
    last = livelog.entries(root / livelog.REL)[-1]
    assert last["kind"] == "error" and all(v not in json.dumps(last) for v in ENV.values())


def test_outcomes_are_scored_once_and_the_report_waits_for_the_sample(root, cfg):
    log = root / livelog.REL
    d3 = dt.datetime(2026, 11, 3, 22, 30, tzinfo=dt.UTC)
    run(
        root,
        cfg,
        now=d3,
        send=True,
        market=mock_market(last=dt.date(2026, 11, 3)),
        post=ok_post([]),
    )
    run(root, cfg, send=True, post=ok_post([]))
    es = livelog.entries(log)
    outs = [e for e in es if e["kind"] == "outcome"]
    t8 = [e for e in es if e["kind"] == "outcome_t8"]
    assert [o["date"] for o in outs] == ["2026-11-03"] and outs[0]["t1"] == "2026-11-06"
    assert [o["date"] for o in t8] == ["2026-11-03"] and t8[0]["quintile"] in range(1, 6)
    assert t8[0]["y"] == int(abs(t8[0]["next_return"]) >= 0.05)
    run(root, cfg, send=True, post=ok_post([]))  # same day again: no re-score
    assert kinds(root).count("outcome") == 1 and kinds(root).count("outcome_t8") == 1
    assert livelog.verify(log) == len(livelog.entries(log))
    rep = livelog.report(log)
    assert rep["status"] == "판정 불가, 서술용" and rep["scored_days"] == 1
    assert rep["commentary_valid_share"] == 0.0 and rep["next_day_t8"]["scored_days"] == 1
    text = log.read_text().splitlines()
    text[0] = text[0].replace('"brief"', '"brief", "x": 1')
    log.write_text("\n".join(text) + "\n")
    with pytest.raises(livelog.LogBroken):
        livelog.verify(log)


# ----------------------------------------------------------------------------- recent 3 years
def live_inputs(root, cfg, market=None, as_of=dt.date(2026, 11, 6)):
    D.fetch(root, NOW, get=getter_for(market or mock_market()))
    frames, _ = D.load(root)
    from soxl_alert.live import quant

    with guard.live_session():
        ranks = quant.vol_ranks(cfg, frames, as_of)
    return frames, ranks


def hand_recent(soxl, ranks, edges, as_of, warmup=130, window=756):
    """An independent count: next close vs today's, the table edges, the last 756 known rows."""
    c = soxl["close"]
    ret = c.shift(-1) / c - 1
    df = pd.DataFrame({"ret": ret, "rank": ranks.reindex(c.index)})
    df["pos"] = np.arange(len(df))
    ok = df[(df.pos >= warmup) & df.ret.notna() & df["rank"].notna()]
    ok = ok[ok.index < pd.Timestamp(as_of)].iloc[-window:]
    q = np.searchsorted(edges, ok["rank"].to_numpy(), side="left") + 1
    qt = np.searchsorted(edges, ranks.loc[pd.Timestamp(as_of)], side="left") + 1
    sel = ok[q == qt]
    big = sel.ret.abs() >= 0.05
    return len(ok), len(sel), big.mean(), (sel.ret >= 0.05).mean(), (sel.ret <= -0.05).mean()


def test_recent_window_uses_the_fixed_edges_and_756_known_rows(root, cfg):
    frames, ranks = live_inputs(root, cfg)
    table = nextday.load(root)
    before = (root / nextday.TABLE).read_bytes()
    with guard.live_session():
        rc = nextday.recent(
            frames["soxl"], ranks, scenarios(root, cfg), NOW.date(), table["edges"], 130
        )
    assert (root / nextday.TABLE).read_bytes() == before  # the table is only read
    assert rc["window_rows"] == 756 and rc["window_complete"]
    assert rc["window_last"] == "2026-11-05"  # today has no next-day result yet
    sess = [d.date() for d in cal.sessions(dt.date(2023, 1, 1), dt.date(2026, 11, 5))]
    assert rc["window_first"] == str(sess[-756])
    assert rc["quintile"] == nextday.today(table, ranks.iloc[-1])["quintile"]
    n_win, n, ev, up, down = hand_recent(frames["soxl"], ranks, table["edges"], NOW.date())
    assert n_win == 756 and rc["rows"] == n and rc["insufficient"] == (n < 30)
    assert rc["event_rate_pct"] == round(100 * ev)
    assert (rc["up_rate_pct"], rc["down_rate_pct"]) == (round(100 * up), round(100 * down))
    # other edges give another answer: the fixed ones are the ones used
    other = nextday.recent(
        frames["soxl"], ranks, scenarios(root, cfg), NOW.date(), [0.2, 0.4, 0.6, 0.8], 130
    )
    assert other["rows"] != rc["rows"] or other["quintile"] != rc["quintile"]


def test_recent_window_is_short_when_history_is_short(root, cfg):
    frames, ranks = live_inputs(root, cfg, market=mock_market(n=700))
    with guard.live_session():
        rc = nextday.recent(
            frames["soxl"],
            ranks,
            scenarios(root, cfg),
            NOW.date(),
            nextday.load(root)["edges"],
            130,
        )
    # 700 bars: ranks from bar 272 on, today excluded -> 700 - 271 - 1 = 428 rows
    assert rc["window_rows"] == 428 and not rc["window_complete"]


def test_short_sample_is_marked_and_its_rates_stay_out_of_the_message_and_llm(root, cfg):
    frames, ranks = live_inputs(root, cfg)
    rare = ranks.copy()
    rare.iloc[:] = 0.05  # everything in Q1 ...
    rare.iloc[-12:] = 0.99  # ... except today and the eleven sessions before it (Q5)
    with guard.live_session():
        rc = nextday.recent(
            frames["soxl"], rare, scenarios(root, cfg), NOW.date(), nextday.load(root)["edges"], 130
        )
    assert rc["quintile"] == 5 and rc["rows"] == 11 and rc["insufficient"]
    nd = {
        "vol_rank": 0.99,
        "quintile": 5,
        "event_rate_pct": 42,
        "up_rate_pct": 23,
        "down_rate_pct": 19,
        "recent": rc,
    }
    alert = {"as_of": "2026-11-06", "horizons": {"3d": {"status": "NORMAL"}}, "regime": None}
    line = LB.message(alert, {}, nd, {"valid": False}).splitlines()[3]
    assert line == "다음 거래일 ±5% 이상: 같은 변동성 구간 과거 42% · 최근 3년 표본 부족 (11행)"
    f = LB.next_day_facts(nd)
    assert f["recent_rows"] == 11 and f["recent_sample_short"]
    assert not any(k.startswith("recent_") and k.endswith("_pct") for k in f)


def test_next_day_line_format():
    alert = {"as_of": "2026-11-06", "horizons": {"3d": {"status": "NORMAL"}}, "regime": None}
    base = {"vol_rank": 0.9, "quintile": 5, "event_rate_pct": 42, "up_rate_pct": 23}
    base["down_rate_pct"] = 19
    rc = {"rows": 87, "insufficient": False, "event_rate_pct": 56, "up_rate_pct": 34}
    rc["down_rate_pct"] = 22
    lines = LB.message(alert, {}, {**base, "recent": rc}, {"valid": False}).splitlines()
    assert lines[3] == (
        "다음 거래일 ±5% 이상: 같은 변동성 구간 과거 42% · 최근 3년 56% (최근 상승 34% / 하락 22%)"
    )
    none = LB.message(alert, {}, {**base, "recent": None}, {"valid": False}).splitlines()[3]
    assert none == "다음 거래일 ±5% 이상: 같은 변동성 구간 과거 42% · 최근 3년 계산 불가"


def test_guard_admits_only_the_listed_descriptive_statistic(root, cfg):
    from soxl_alert.alerting import tiers
    from soxl_alert.features.dataset import build_dataset
    from soxl_alert.models.baselines import LogReg
    from soxl_alert.optimize.calibration import Calibrator

    frames, ranks = live_inputs(root, cfg)
    soxl = frames["soxl"]
    assert guard.is_live(soxl) and guard.DESCRIPTIVE == {
        "recent_next_day_frequency",
        "t7_barrier_width",
        "ma20_arithmetic",  # decision record 32
        "swing_conditions",  # decision record 37
        "bear_alert",  # decision record 38
    }
    X = pd.DataFrame({"a": [0.0, 1.0, 2.0, 3.0]})
    y = np.array([0, 1, 0, 1])
    with guard.live_session():
        guard.allow_descriptive("recent_next_day_frequency", soxl)
        rc = nextday.recent(
            soxl, ranks, scenarios(root, cfg), NOW.date(), nextday.load(root)["edges"], 130
        )
        assert rc["role"] == "descriptive"
        for name in ("threshold choice", "model fit", "calibration fit", "recent_frequency"):
            with pytest.raises(guard.LiveDataMisuse):
                guard.allow_descriptive(name, soxl)
        for call in (  # the training side is still closed in the same session
            lambda: LogReg(columns=("a",)).fit(X, y),
            lambda: Calibrator("platt").fit(np.array([0.1, 0.9]), np.array([0, 1])),
            lambda: tiers.threshold([0.1, 0.2, 0.3], 0.15),
            lambda: tiers.threshold(ranks.dropna().to_numpy(), 0.15),
            lambda: build_dataset(cfg),
        ):
            with pytest.raises(guard.LiveDataMisuse):
                call()
    with pytest.raises(guard.LiveDataMisuse):  # and outside it, for live-marked data
        tiers.threshold(guard.mark_live(pd.Series([0.1, 0.2, 0.3])), 0.15)


def test_fetch_asks_for_1200_sessions_and_t7_score_ignores_the_length(root, cfg):
    urls = []
    get = getter_for(mock_market())

    def spy(url, timeout=30.0):
        urls.append(url)
        return get(url, timeout)

    D.fetch(root, NOW, get=spy)
    start = dt.datetime.fromtimestamp(int(re.search(r"period1=(\d+)", urls[0]).group(1)), dt.UTC)
    sess = cal.sessions(dt.date(2019, 1, 1), NOW.date())
    assert start.date() == sess[-D.HISTORY_SESSIONS].date() and D.HISTORY_SESSIONS == 1200
    assert D.HISTORY_SESSIONS >= 756 + 1 + 272 + 130
    frames, _ = D.load(root)
    assert len(frames["soxl"]) == 1200
    from soxl_alert.live import quant

    short = {k: guard.mark_live(v.iloc[-800:].copy()) for k, v in frames.items()}
    with guard.live_session():
        a = quant.alert(root, cfg, frames, NOW.date())["horizons"]["3d"]
        b = quant.alert(root, cfg, short, NOW.date())["horizons"]["3d"]
    assert a["raw_score"] == pytest.approx(b["raw_score"], abs=1e-12) and a["status"] == b["status"]


def test_recent_values_never_move_the_stage_and_reach_json_and_live_log(root, cfg, monkeypatch):
    res = run(root, cfg)  # dry-run
    out = json.loads(Path(res["json"]).read_text())
    rc = out["next_day"]["recent"]
    assert out["next_day"]["recent_note"] == nextday.RECENT_NOTE and rc["window_rows"] == 756
    assert "최근 3년" in res["message"]
    fake = {**rc, "event_rate_pct": 99, "up_rate_pct": 99, "down_rate_pct": 0, "rows": 500}
    fake["insufficient"] = False
    with monkeypatch.context() as mp:
        mp.setattr(nextday, "recent", lambda *a, **k: fake)
        res2 = run(root, cfg)  # dry-run with absurd recent values
    out2 = json.loads(Path(res2["json"]).read_text())
    assert out2["final_stage"] == out["final_stage"]
    assert out2["horizons"]["3d"]["raw_score"] == out["horizons"]["3d"]["raw_score"]
    assert "최근 3년 99%" in res2["message"]
    run(root, cfg, send=True, post=ok_post([]))
    brief = [e for e in livelog.entries(root / livelog.REL) if e["kind"] == "brief"][0]
    assert brief["recent_rows"] == rc["rows"] and brief["recent_window_rows"] == 756
    assert brief["recent_event_rate_pct"] == rc["event_rate_pct"]
    assert brief["recent_up_rate_pct"] == rc["up_rate_pct"]
    assert brief["recent_down_rate_pct"] == rc["down_rate_pct"]
    assert brief["recent_sample_short"] == rc["insufficient"]


# ----------------------------------------------------------------------------- record 27
FIRST_RUN = json.loads((ROOT / "tests/fixtures/live/gemini_first_run_2026-11-09.json").read_text())


def api_doc(text_parts, finish="STOP", thoughts=None, prompt=900, out=150):
    """A generateContent response document (field names from the Gemini API reference)."""
    usage = {"promptTokenCount": prompt, "candidatesTokenCount": out}
    if thoughts is not None:
        usage["thoughtsTokenCount"] = thoughts
    usage["totalTokenCount"] = prompt + out + (thoughts or 0)
    return {
        "candidates": [{"content": {"role": "model", "parts": text_parts}, "finishReason": finish}],
        "usageMetadata": usage,
    }


def first_run_doc(i):
    r = FIRST_RUN["replies"][i]
    u = r["usage"]
    doc = api_doc([{"text": r["reply"]}], r["usage"]["finish_reason"], None, u["prompt_tokens"])
    doc["usageMetadata"] = {
        "promptTokenCount": u["prompt_tokens"],
        "candidatesTokenCount": u["output_tokens"],
        "totalTokenCount": u["total_tokens"],
    }
    return doc


def scripted_gemini(docs, bodies):
    """gemini.generate over a fake transport answering ``docs`` in turn (last one repeats)."""
    import functools

    queue = list(docs)

    def post(url, body, headers, timeout):
        bodies.append(json.loads(body))
        doc = queue.pop(0) if len(queue) > 1 else queue[0]
        return json.dumps(doc(json.loads(body)) if callable(doc) else doc).encode()

    return functools.partial(gemini.generate, post=post)


def test_request_sets_minimal_thinking_json_mime_and_2048_tokens():
    b = gemini.request_body("p", 2048, "gemini-3.6-flash")["generationConfig"]
    assert b["maxOutputTokens"] == 2048 and b["responseMimeType"] == "application/json"
    assert b["thinkingConfig"] == {"thinkingLevel": "MINIMAL"}
    assert gemini.DEFAULT_MODEL == "gemini-3.6-flash" and DB.MAX_OUTPUT_TOKENS == 2048
    for model, level in (
        ("gemini-3.5-flash-lite", "MINIMAL"),
        ("gemini-3-flash-preview", "MINIMAL"),
        ("gemini-3.8-flash", "LOW"),
        ("gemini-3.1-pro-preview", "LOW"),
    ):
        assert gemini.request_body("p", 10, model)["generationConfig"]["thinkingConfig"] == {
            "thinkingLevel": level
        }
    for model in ("gemini-2.5-flash", "gemini-2.5-pro", "some-new-model"):  # unknown: nothing sent
        assert "thinkingConfig" not in gemini.request_body("p", 10, model)["generationConfig"]
    assert DB.MAX_CALLS == 24 and DB.MAX_RULE_CALLS == 12


def test_first_run_replies_are_truncations_retried_with_a_doubled_limit(root, cfg):
    facts = facts_of(root, cfg)
    bodies = []
    docs = [first_run_doc(i) for i in range(4)]  # the four real replies, then the last repeats
    r = DB.run(facts, env=ENV, generate=scripted_gemini(docs, bodies))
    # every role is cut twice per ask (4 calls each): all three left out -> discarded as truncated
    assert not r["valid"] and r["code"] == "truncated" and r["truncated_calls"] == 12
    tech = [x for x in r["rounds"] if x["role"] == "technical"]
    assert [(x["attempt"], x["truncation_retry"], x["max_output_tokens"]) for x in tech] == [
        (1, 0, 2048),
        (1, 1, 4096),
        (2, 0, 2048),
        (2, 1, 4096),
    ]
    assert [x["reply"] for x in tech] == [f["reply"] for f in FIRST_RUN["replies"]]
    assert all(x["truncated"] and "MAX_TOKENS" in x["errors"][0] for x in tech)
    assert [b["generationConfig"]["maxOutputTokens"] for b in bodies[:4]] == [
        2048,
        4096,
        2048,
        4096,
    ]
    assert all(
        b["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "MINIMAL" for b in bodies
    )
    assert tech[0]["usage"]["finish_reason"] == "MAX_TOKENS"
    assert tech[0]["usage"]["total_tokens"] == 1459


def http_error(code, description):
    import io
    import urllib.error

    body = json.dumps({"ok": False, "error_code": code, "description": description}).encode()
    return urllib.error.HTTPError(
        "https://api.telegram.org/bot" + ENV["TELEGRAM_BOT_TOKEN"] + "/sendMessage",
        code,
        "Forbidden" if code == 403 else "Bad Request",
        {},
        io.BytesIO(body),
    )


def failing_post(code, description):
    def post(url, body, headers, timeout):
        raise http_error(code, description)

    return post


@pytest.mark.parametrize(
    ("code", "description", "words"),
    [
        (403, "Forbidden: bot can't initiate conversation with a user", "Start"),
        (403, "Forbidden: bots can't send messages to bots", "봇 자신의 id"),
        (403, "Forbidden: bot was blocked by the user", "차단"),
        (400, "Bad Request: chat not found", "chat id"),
    ],
)
def test_telegram_http_errors_carry_the_description_and_a_korean_hint(code, description, words):
    with pytest.raises(telegram.TelegramError) as ei:
        telegram.send("x", env=ENV, post=failing_post(code, description))
    msg = str(ei.value)
    assert msg == f"Telegram HTTP {code}: {description}"
    h = telegram.hint_from_text(msg)
    assert h and words in h
    import io

    out = io.StringIO()
    assert LB.print_failure_hint(secrets.safe(ei.value, ENV), out) == h
    assert out.getvalue().startswith("::error title=텔레그램 전송 실패::")
    for v in ENV.values():
        assert v not in out.getvalue()


def test_telegram_description_is_masked_and_unknown_errors_get_no_hint():
    bad = f"Unauthorized: token {ENV['TELEGRAM_BOT_TOKEN']} chat {ENV['TELEGRAM_CHAT_ID']}"
    with pytest.raises(telegram.TelegramError) as ei:
        telegram.send("x", env=ENV, post=failing_post(401, bad))
    assert ENV["TELEGRAM_BOT_TOKEN"] not in str(ei.value)
    assert ENV["TELEGRAM_CHAT_ID"] not in str(ei.value)
    assert telegram.hint_from_text(str(ei.value)) is None


def test_a_failed_send_leaves_no_brief_line_so_a_rerun_sends(root, cfg):
    desc = "Forbidden: bot can't initiate conversation with a user"
    with pytest.raises(Exception) as ei:
        run(root, cfg, send=True, post=failing_post(403, desc))
    assert desc in str(ei.value) and LB.failure_hint(ei.value)
    assert kinds(root) == ["error"]
    assert desc in livelog.entries(root / livelog.REL)[0]["error"]
    sent = []
    res = run(root, cfg, send=True, post=ok_post(sent))
    assert res["sent"] and len(sent) == 1
    assert kinds(root).count("brief") == 1


# barrier width
def test_alert_line_shows_todays_t7_barrier_by_the_label_code(root, cfg):
    res = run(root, cfg, send=True, post=ok_post([]))
    out = json.loads(Path(res["json"]).read_text())
    b = out["t7_barrier"]
    frames, _ = D.load(root)
    c = frames["soxl"]["close"]
    sigma = np.log(c).diff().iloc[-20:].std(ddof=1)  # independent: 2 x sigma_20 x sqrt(3)
    assert b["up_pct"] == round(100 * 2 * sigma * np.sqrt(3), 1) == -b["down_pct"]
    assert b["label"] == "barrier_vol, 3, any" and b["role"] == "descriptive"
    stage = LB.STAGE_KO[out["final_stage"]]
    assert f"3일 내 큰 변동 경보: {stage} (기준 ±{round(b['up_pct'])}%)" in res["message"]
    brief = [e for e in livelog.entries(root / livelog.REL) if e["kind"] == "brief"][0]
    assert (brief["barrier_up_pct"], brief["barrier_down_pct"]) == (b["up_pct"], b["down_pct"])
    assert out["facts"]["quant"]["barrier_up_pct"] == b["up_pct"]


def test_barrier_never_moves_the_stage_and_asymmetric_barriers_read_plus_minus(
    root, cfg, monkeypatch
):
    from soxl_alert.live import quant

    res = run(root, cfg)
    out = json.loads(Path(res["json"]).read_text())
    monkeypatch.setattr(quant, "barrier", lambda *a, **k: {"up_pct": 31.2, "down_pct": -24.4})
    res2 = run(root, cfg)
    out2 = json.loads(Path(res2["json"]).read_text())
    assert out2["final_stage"] == out["final_stage"]
    assert out2["horizons"]["3d"]["raw_score"] == out["horizons"]["3d"]["raw_score"]
    assert "(기준 +31% / −24%)" in res2["message"]


# ----------------------------------------------------------------------------- external scheduler
def gh_expr(expr: str, event: str, mode: str):
    """Evaluate the workflow's ${{ }} expression for an event and input (GitHub's && / || return
    an operand, as Python's and / or do; '' is falsy in both)."""
    body = expr.strip().removeprefix("${{").removesuffix("}}")
    body = body.replace("&&", " and ").replace("||", " or ").replace("!(", " not (")
    body = body.replace("github.event_name", "EVENT").replace("inputs.mode", "MODE")
    body = body.replace("steps.pre.outputs.ready", "'true'").replace("always()", "True")
    return eval(body, {"EVENT": event, "MODE": mode})  # noqa: S307 (fixed test expressions)


def test_workflow_modes_and_the_single_backup_schedule():
    import yaml

    wf = yaml.safe_load((ROOT / ".github/workflows/live-brief.yml").read_text())
    on = wf[True]
    assert on["schedule"] == [{"cron": "0 1 * * 2-6"}]  # 01:00 UTC Tue-Sat = 10:00 KST
    assert on["workflow_dispatch"]["inputs"]["mode"]["options"] == ["send", "dry-run", "retry"]
    assert wf["concurrency"] == {"group": "live-brief", "cancel-in-progress": False}
    steps = {s.get("name", s.get("uses")): s for s in wf["jobs"]["brief"]["steps"]}
    env = steps["Brief"]["env"]
    commit = next(v for k, v in steps.items() if k and k.startswith("Commit the live log"))["if"]
    cases = {  # (event, input) -> (MODE, RETRY, live log committed)
        ("workflow_dispatch", "send"): ("send", "", True),
        ("workflow_dispatch", "retry"): ("send", "--retry", True),
        ("workflow_dispatch", "dry-run"): ("dry-run", "", False),
        ("schedule", ""): ("send", "--retry", True),
    }
    for (event, mode), want in cases.items():
        got = (
            gh_expr(env["MODE"], event, mode),
            gh_expr(env["RETRY"], event, mode),
            bool(gh_expr("${{ " + commit + " }}", event, mode)),
        )
        assert got == want, (event, mode, got)
    assert "soxl-alert brief --$MODE $QUIET $RETRY" in steps["Brief"]["run"]


def test_send_then_retry_then_backup_sends_once(root, cfg):
    sent = []
    res = run(root, cfg, send=True, post=ok_post(sent))
    assert res["status"] == "BRIEFED" and len(sent) == 1
    log = (root / livelog.REL).read_bytes()
    for now in (NOW + dt.timedelta(hours=1), NOW + dt.timedelta(hours=2, minutes=30)):
        r = run(root, cfg, now=now, send=True, retry=True, post=ok_post(sent))  # retry, backup
        assert r == {"status": "ALREADY_BRIEFED", "date": "2026-11-06", "sent": False}
    assert len(sent) == 1 and (root / livelog.REL).read_bytes() == log


def test_a_retry_that_replaced_a_cancelled_pending_send_still_sends_once(root, cfg):
    """Concurrency cancels a pending run when a newer one queues; the retry that takes the place
    of a cancelled send sends the day itself, and a later send does not send it again."""
    sent = []
    r = run(root, cfg, send=True, retry=True, post=ok_post(sent))
    assert r["status"] == "BRIEFED" and len(sent) == 1
    r2 = run(root, cfg, now=NOW + dt.timedelta(hours=1), send=True, post=ok_post(sent))
    assert r2["status"] == "ALREADY_BRIEFED" and len(sent) == 1
    assert kinds(root).count("brief") == 1


# ----------------------------------------------------------------------------- record 28
REJECTED_1109 = json.loads(
    (ROOT / "tests/fixtures/live/gemini_2026-11-09_quant_rejected.json").read_text()
)


def test_dry_run_on_a_briefed_day_runs_to_the_end_and_writes_nothing_to_the_log(
    root, cfg, monkeypatch
):
    v12_route(monkeypatch)
    sent = []
    run(root, cfg, send=True, post=ok_post(sent))
    before = (root / livelog.REL).read_bytes()
    later = NOW + dt.timedelta(hours=3)
    res = run(root, cfg, now=later, use_llm=True, generate=echo_llm)  # dry-run
    assert res["status"] == "BRIEFED" and res["mode"] == "dry-run" and not res["sent"]
    assert Path(res["json"]).parent == root / "live" / "dryrun"
    out = json.loads(Path(res["json"]).read_text())
    assert out["as_of"] == "2026-11-06" and out["commentary"]["valid"]
    assert "AI 토론" in res["message"] and "- 기술: " in res["message"]
    assert "해설 검증: 유효" in res["commentary_summary"]
    assert (root / livelog.REL).read_bytes() == before and len(sent) == 1


# ----------------------------------------------------------------------------- record 29
DRYRUN_1110 = json.loads(
    (ROOT / "tests/fixtures/live/gemini_2026-11-10_dryrun_commentary.json").read_text()
)


def input_1109():
    """The live-v5 input of the real 2026-11-09 session, from that run's recorded facts."""
    from soxl_alert.live import llminput

    f = REJECTED_1109["facts_live_v3"]
    nd0 = f["next_day"]
    nd = {k: nd0[k] for k in ("quintile", "event_rate_pct", "up_rate_pct", "down_rate_pct")}
    nd["recent"] = {
        "rows": nd0["recent_rows"],
        "insufficient": nd0["recent_sample_short"],
        "event_rate_pct": nd0["recent_event_rate_pct"],
        "up_rate_pct": nd0["recent_up_rate_pct"],
        "down_rate_pct": nd0["recent_down_rate_pct"],
    }
    alert = {
        "as_of": "2026-11-09",
        "horizons": {"3d": {"status": "NORMAL"}},
        "t7_barrier": {
            "up_pct": f["quant"]["barrier_up_pct"],
            "down_pct": f["quant"]["barrier_down_pct"],
        },
    }
    return llminput.build(alert, f, nd)


def numbers_in(lines):
    return [abs(float(m)) for line in lines for m in DB.NUMBER.findall(line)]


def test_llm_input_is_readable_and_carries_no_backtest_or_internal_names(root, cfg):
    facts = facts_of(root, cfg)
    assert facts["stage"] in LB.STAGE_KO.values()
    text = json.dumps(facts, ensure_ascii=False)
    for gone in (
        "backtest", "적중률", "재현율", "경보율", "raw_score", "threshold", "Cutler", "EMA",
        "rv_20", "vix_rank", "top_features", "barrier_", "NORMAL", "WATCH", "HIGH ALERT",
    ):  # fmt: skip
        assert gone not in text, gone
    items = facts["technical"] + facts["quant"] + facts["regime"]
    assert all(set(x) <= {"name", "value", "unit"} and "_" not in x["name"] for x in items)
    by = {x["name"]: x["value"] for x in items}
    assert isinstance(by["VIX 1년 순위"], int) and isinstance(by["SOXL 20일 변동성(연율)"], int)
    assert isinstance(by["3일 기준 폭(±)"], int)
    assert DB.PROMPT_VERSION in (
        "live-v8",
        "live-v9",
        "live-v10",
        "live-v11",
        "live-v12",
    ) and "backtest" not in json.dumps(facts)


def test_message_numbers_are_the_llm_input_numbers(root, cfg):
    res = run(root, cfg, use_llm=True, generate=echo_llm)
    out = json.loads(Path(res["json"]).read_text())
    head = res["message"].split("AI 토론")[0].splitlines()[1:]
    # decision record 38: the bear alert lines stay out of the LLM input (and out of this lock)
    head = [x for x in head if not x.startswith(("하락장 경고", "반등 신호", "▶ 하락장"))]
    allowed = DB.allowed_numbers(out["llm_input"])
    assert all(v in allowed for v in numbers_in(head))
    # and on the real 2026-11-09 message (whole percents, two-decimal prices)
    real = input_1109()
    by = {x["name"]: x["value"] for x in real["technical"] + real["quant"] + real["regime"]}
    assert (by["3일 기준 폭(±)"], by["VIX 1년 순위"], by["SOXL 20일 변동성(연율)"]) == (56, 80, 255)
    allowed_real = DB.allowed_numbers(real)
    assert all(v in allowed_real for v in numbers_in(DRYRUN_1110["message_head"]))


def test_the_1110_dry_run_lines_break_the_v5_rules_for_the_reasons_seen():
    facts = input_1109()
    allowed = DB.allowed_numbers(facts)
    c = DRYRUN_1110["commentary"]

    def errs(key, kind="opinion"):
        data = {"stage": "정상", "opinion": c[key], "target": "기술"}
        return " | ".join(DB.check_reply(data, facts, allowed, kind, ("기술", "퀀트", "국면")))

    assert "English stage name 'NORMAL'" in errs("technical") and "too long" in errs("technical")
    q = errs("quant")
    assert "variable name 'barrier_up_pct'" in q and "backtest record" in q
    r = errs("regime")
    assert "variable name 'quant.stage'" in r and "number 2.5549" in r and "number 0.8016" in r
    for key in ("critic", "rebuttal", "summary"):
        e = errs(key, "summary")
        assert "backtest record" in e and "too long" in e and "too many sentences" in e
    assert DRYRUN_1110["commentary_chars"] > 1400


def test_stage_and_variable_name_rules():
    facts = input_1109()  # today: 정상
    allowed = DB.allowed_numbers(facts)

    def ok(text, stage="정상"):
        return DB.check_reply({"stage": stage, "opinion": text}, facts, allowed) == []

    assert ok("오늘 경보 단계는 정상이고 3일 기준 폭은 ±56%다.")
    assert not ok("오늘 단계는 NORMAL이다.")  # English, today's included
    assert not ok("오늘은 normal 상태다.")
    assert not ok("관찰 단계에 가깝다.")  # another Korean stage
    assert not ok("barrier_up_pct가 넓다.") and not ok("quant.stage는 정상이다.")
    assert not ok("백테스트 적중률을 보면 낮다.")
    assert not ok("오늘 단계는 정상이다.", stage="관찰")
    high = dict(facts, stage="높은 경고")
    assert (
        DB.check_reply({"stage": "높은 경고", "opinion": "높은 경고 단계다."}, high, allowed) == []
    )  # today's own name is not "another stage"


def test_critic_names_one_opinion_and_only_that_role_answers(root, cfg):
    facts = facts_of(root, cfg)
    gen = role_llm(
        {
            "critic": [("퀀트", "퀀트 의견은 표본이 작다는 한계를 가볍게 봤다.")],
            "answer": ["최근 3년 표본 수도 함께 봤다."],
        }
    )
    c = DB.run(facts, env=ENV, generate=gen)
    assert c["valid"] and c["critique"] == {
        "target": "quant",
        "text": "퀀트 의견은 표본이 작다는 한계를 가볍게 봤다.",
    }
    assert [(r["kind"], r["role"]) for r in c["rounds"]] == [
        ("opinion", "technical"),
        ("opinion", "quant"),
        ("opinion", "regime"),
        ("critic", "critic"),
        ("answer", "quant"),
        ("summary", "summary"),
    ]
    lines = LB.commentary_lines(c)
    assert "- 비판(퀀트 의견): 퀀트 의견은 표본이 작다는 한계를 가볍게 봤다." in lines
    assert "- 답변(퀀트): 최근 3년 표본 수도 함께 봤다." in lines
    assert sum(1 for x in lines if x.startswith("- 답변")) == 1


def test_a_critique_of_a_dropped_opinion_is_refused_and_the_answer_skipped(root, cfg):
    facts = facts_of(root, cfg)
    gen = role_llm({"quant": ["단계는 WATCH다."], "critic": [("퀀트", "퀀트가 틀렸다.")]})
    c = DB.run(facts, env=ENV, generate=gen)
    assert c["valid"] and set(c["excluded"]) == {"quant", "critic", "answer"}
    assert c["excluded"]["answer"]["code"] == "skipped" and c["answer"] is None
    crit = [r for r in c["rounds"] if r["kind"] == "critic"]
    assert len(crit) == 2 and any(
        "target '퀀트' is not one of the opinions" in e for e in crit[0]["errors"]
    )
    lines = LB.commentary_lines(c)
    assert "- 퀀트: 제외 (규칙 위반)" in lines and "- 비판: 제외 (규칙 위반)" in lines
    assert not any(x.startswith("- 답변") for x in lines)


def test_a_too_long_reply_is_asked_again_once_then_left_out(root, cfg):
    facts = facts_of(root, cfg)
    long = "입력 숫자로만 말한다" + "가" * 115
    assert len(long) > 120
    c = DB.run(facts, env=ENV, generate=role_llm({"technical": [long, "짧게 다시 말한다."]}))
    tech = [r for r in c["rounds"] if r["role"] == "technical" and r["kind"] == "opinion"]
    assert c["valid"] and [r["attempt"] for r in tech] == [1, 2]
    assert (
        f"too long: {len(long)} characters (limit 120)" in tech[0]["errors"][0]
        and tech[1]["errors"] == []
    )
    c2 = DB.run(facts, env=ENV, generate=role_llm({"technical": [long]}))
    assert c2["valid"] and "technical" in c2["excluded"]


def test_the_whole_commentary_is_at_most_600_characters(root, cfg):
    facts = facts_of(root, cfg)
    full = {
        "technical": ["가" * 120],
        "quant": ["나" * 120],
        "regime": ["국면과 VIX" + "다" * 113],  # live-v7: market context
        "critic": [("기술", "약할 수 있다" + "라" * 73)],  # live-v6: a reason
        "answer": ["VIX" + "마" * 77],  # live-v10: a new input item
        "summary": ["되찾는지" + "바" * 76],  # live-v6: a conditional watch point
    }
    c = DB.run(facts, env=ENV, generate=role_llm(full))
    assert c["valid"] and c["chars"] == 600 == 3 * 120 + 3 * 80
    res = run(root, cfg, use_llm=True, generate=role_llm(full))
    out = json.loads(Path(res["json"]).read_text())
    assert (
        out["message_chars"] == len(res["message"]) and "메시지 전체" in res["commentary_summary"]
    )


def test_fewer_than_two_opinions_discards_everything_a_failed_summary_only_itself(root, cfg):
    facts = facts_of(root, cfg)
    one = DB.run(facts, env=ENV, generate=role_llm({"quant": ["WATCH"], "regime": ["WATCH"]}))
    assert not one["valid"] and "fewer than 2" in one["reason"] and one["opinions"] == {}
    # decision record 35 (live-v9): a failed summary leaves out the summary alone (it used to
    # discard the whole commentary)
    no_sum = DB.run(facts, env=ENV, generate=role_llm({"summary": ["오늘 단계는 NORMAL이다."]}))
    assert no_sum["valid"] and no_sum["partial"] and no_sum["summary"] is None
    assert no_sum["excluded"]["summary"]["code"] == "rejected" and len(no_sum["opinions"]) == 3
    alert = {"as_of": "2026-11-06", "horizons": {"3d": {"status": "NORMAL"}}, "regime": None}
    assert LB.message(alert, {}, None, no_sum).splitlines()[-1] == "요약: 제외 (규칙 위반)"


def test_role_validity_and_lengths_reach_the_live_log_and_the_report(root, cfg, monkeypatch):
    v12_route(monkeypatch)
    run(
        root,
        cfg,
        send=True,
        post=ok_post([]),
        use_llm=True,
        generate=role_llm({"quant": ["WATCH"]}),
    )
    brief = [e for e in livelog.entries(root / livelog.REL) if e["kind"] == "brief"][0]
    assert brief["commentary_valid"] and brief["commentary_roles"]["quant"] is False
    assert brief["commentary_chars"] > 0 and brief["message_chars"] > brief["commentary_chars"]
    rep = livelog.report(root / livelog.REL)
    assert rep["commentary_role_valid_share"]["quant"] == 0.0
    assert rep["commentary_role_valid_share"]["technical"] == 1.0


def test_repetition_of_the_summary_is_recorded_but_never_judged(root, cfg, monkeypatch):
    v12_route(monkeypatch)
    from soxl_alert.live import repetition

    assert repetition.jaccard("오늘 상태는 넓은 폭이다.", "오늘 상태는 넓은 폭이다") == 1.0
    assert repetition.jaccard("가나다라", "마바사아") == 0.0
    same = role_llm(
        {"summary": ["오늘 상태는 변동성이 크고 기준 폭이 넓다. 폭이 좁아지는지 본다."]}
    )
    d3 = dt.datetime(2026, 11, 3, 22, 30, tzinfo=dt.UTC)
    run(root, cfg, now=d3, send=True, market=mock_market(last=dt.date(2026, 11, 3)),
        post=ok_post([]), use_llm=True, generate=same)  # fmt: skip
    res = run(root, cfg, send=True, post=ok_post([]), use_llm=True, generate=same)
    out = json.loads(Path(res["json"]).read_text())
    rep = out["repetition"]
    assert rep["compared"] == [{"date": "2026-11-03", "similarity": 1.0}] and rep["mean"] == 1.0
    assert out["commentary"]["valid"]  # a repeated summary is not rejected
    assert livelog.report(root / livelog.REL)["summary_similarity_mean"] == 1.0
    assert "반복(최근 요약과 유사도): 평균 1.0" in res["commentary_summary"]


# ----------------------------------------------------------------------------- record 30
def market_where(last_by_symbol):
    """The mock market with each symbol cut at its own last date (default 2026-11-06)."""
    full = mock_market()
    out = {}
    for sym, (dates, c, v) in full.items():
        last = last_by_symbol.get(sym, dt.date(2026, 11, 6))
        keep = [i for i, d in enumerate(dates) if d <= last]
        out[sym] = ([dates[i] for i in keep], c[keep], v[keep])
    return out


def sequenced_getter(markets, seen):
    """Answer fetch n (all five symbols) from markets[n] (the last one repeats); record hosts."""
    state = {"calls": 0}

    def get(url, timeout=30.0):
        n = state["calls"] // len(D.SYMBOLS)
        state["calls"] += 1
        seen.append(url.split("/v8/")[0].removeprefix("https://"))
        return getter_for(markets[min(n, len(markets) - 1)])(url, timeout)

    return get


def test_a_missing_bar_is_fetched_again_from_query2_and_then_briefed(root, cfg):
    hosts, waits, said = [], [], []
    late = market_where({"SOXL": dt.date(2026, 11, 5)})
    res = run(
        root,
        cfg,
        send=True,
        post=ok_post([]),
        getter=sequenced_getter([late, mock_market()], hosts),
        sleep=waits.append,
        say=said.append,
    )
    assert res["status"] == "BRIEFED" and waits == [30]
    assert hosts == ["query1.finance.yahoo.com"] * 5 + ["query2.finance.yahoo.com"] * 5
    out = json.loads(Path(res["json"]).read_text())
    a = out["fetch_attempts"]
    assert [x["host"] for x in a] == list(D.HOSTS) and not a[0]["tickers"]["SOXL"]["has_expected"]
    assert a[1]["tickers"]["SOXL"]["last"] == "2026-11-06"
    assert a[0]["tickers"]["SOXL"]["regular_market_time"] and a[0]["tickers"]["SOXL"]["rows"] > 0
    assert any("Yahoo 시도 1" in x and "SOXL 마지막 2026-11-05 (행 없음" in x for x in said)
    assert "티커별 마지막 날짜: SOXL 2026-11-06" in res["tickers_line"]
    assert kinds(root) == ["brief"]


def test_still_missing_after_three_refetches_is_no_data_and_a_later_retry_briefs(root, cfg):
    hosts, waits = [], []
    late = market_where({"SOXL": dt.date(2026, 11, 5)})
    res = run(
        root, cfg, send=True, post=ok_post([]),
        getter=sequenced_getter([late], hosts), sleep=waits.append,
    )  # fmt: skip
    assert res["status"] == "NO_DATA" and waits == [30, 60, 120] and len(hosts) == 20
    assert "SOXL after 4 fetches" in res["reason"] and "SOXL 2026-11-05" in res["reason"]
    line = livelog.entries(root / livelog.REL)[-1]
    assert line["kind"] == "no_data" and line["attempts"] == 4 and line["missing"] == ["SOXL"]
    assert line["tickers"]["SOXL"] == "2026-11-05" and line["tickers"]["SPY"] == "2026-11-06"
    later = run(root, cfg, now=NOW + dt.timedelta(hours=2), send=True, retry=True, post=ok_post([]))
    assert later["status"] == "BRIEFED" and kinds(root) == ["no_data", "brief"]


def test_a_bar_missing_only_for_vix_names_vix_and_does_not_brief(root, cfg):
    hosts, waits = [], []
    no_vix = market_where({"^VIX": dt.date(2026, 11, 5)})
    res = run(
        root, cfg, send=True, post=ok_post([]),
        getter=sequenced_getter([no_vix], hosts), sleep=waits.append,
    )  # fmt: skip
    assert res["status"] == "NO_DATA" and res["missing"] == ["^VIX"] and waits == [30, 60, 120]
    assert "no bar for 2026-11-06 yet in ^VIX" in res["reason"]
    # one that comes back on a refetch is briefed, with the per-ticker record
    hosts2 = []
    res2 = run(
        root, cfg, send=True, post=ok_post([]),
        getter=sequenced_getter([no_vix, no_vix, mock_market()], hosts2),
    )  # fmt: skip
    out = json.loads(Path(res2["json"]).read_text())
    assert res2["status"] == "BRIEFED" and len(out["fetch_attempts"]) == 3
    assert not out["fetch_attempts"][1]["tickers"]["^VIX"]["has_expected"]


def test_chart_url_hosts_and_response_freshness():
    url = D.chart_url("SOXL", dt.date(2026, 11, 2), dt.date(2026, 11, 6), D.HOSTS[1])
    assert url.startswith("https://query2.finance.yahoo.com/v8/finance/chart/SOXL?")
    with pytest.raises(ValueError):
        D.chart_url("SOXL", dt.date(2026, 11, 2), dt.date(2026, 11, 6), "evil.example.com")
    payload = chart_payload([dt.date(2026, 11, 5), dt.date(2026, 11, 6)], [1.0, 2.0], [1, 1])
    m = D.chart_meta(payload)
    assert m["response_rows"] == 2 and m["last_timestamp"].startswith("2026-11-06")
    assert m["regular_market_time"].startswith("2026-11-06")
    assert D.USER_AGENT.startswith("soxl-alert/")  # the same honest User-Agent on both hosts


# ------------------------------------------------------------------- record 30 (null rows)
def _null_last(payload: bytes) -> bytes:
    doc = json.loads(payload)
    res = doc["chart"]["result"][0]
    for c in ("open", "high", "low", "close"):
        res["indicators"]["quote"][0][c][-1] = None
    res["indicators"]["adjclose"][0]["adjclose"][-1] = None
    return json.dumps(doc).encode()


def _with_dividend(payload: bytes, day) -> bytes:
    doc = json.loads(payload)
    t = int(dt.datetime.combine(day, dt.time(13, 30), dt.UTC).timestamp())
    doc["chart"]["result"][0]["events"] = {"dividends": {str(t): {"amount": 0.01, "date": t}}}
    return json.dumps(doc).encode()


def _intraday(day, c, v, rmp, volume_scale=1.0):
    """78 five-minute bars whose fold is the mock daily bar (o = 0.995c, h = 1.03c, l = 0.97c)."""
    start = dt.datetime.combine(day, dt.time(9, 30), D.ET)
    ts = [int((start + dt.timedelta(minutes=5 * i)).timestamp()) for i in range(78)]
    o = [c] * 78
    o[0] = c * 0.995
    h = [c] * 78
    h[10] = c * 1.03
    lo = [c] * 78
    lo[20] = c * 0.97
    vol = [v * volume_scale / 78] * 78
    rmt = int(dt.datetime.combine(day, dt.time(16, 0), D.ET).timestamp())
    return json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "meta": {
                            "exchangeTimezoneName": "America/New_York",
                            "regularMarketTime": rmt,
                            "regularMarketPrice": rmp,
                        },
                        "timestamp": ts,
                        "indicators": {
                            "quote": [
                                {"open": o, "high": h, "low": lo, "close": [c] * 78, "volume": vol}
                            ]
                        },
                    }
                ],
                "error": None,
            }
        }
    ).encode()


def yahoo(
    market, null_last=(), null_5d=(), rmp_shift=0.0, dividend=(), volume_scale=1.0, urls=None
):
    """Fake chart API: daily (period1/period2), range=5d, and 5-minute intraday requests."""
    import urllib.parse as up

    def get(url, timeout=30.0):
        if urls is not None:
            urls.append(url)
        sym = up.unquote(url.split("/chart/")[1].split("?")[0])
        qs = up.parse_qs(url.split("?")[1])
        dates, c, v = market[sym]
        adj = 0.98 if sym == "SOXL" else 1.0
        if qs.get("interval") == ["5m"]:
            day = dt.datetime.fromtimestamp(int(qs["period1"][0]), D.ET).date()
            i = dates.index(day)
            p = _intraday(
                day, float(c[i]), float(v[i]), float(c[i]) * (1 + rmp_shift), volume_scale
            )
            return _with_dividend(p, day) if sym in dividend else p
        if qs.get("range") == ["5d"]:
            p = chart_payload(dates[-5:], c[-5:], v[-5:], adj_factor=adj)
            p = _null_last(p) if sym in null_5d else p
            return _with_dividend(p, dates[-1]) if sym in dividend else p
        p = chart_payload(dates, c, v, adj_factor=adj)
        return _null_last(p) if sym in null_last else p

    return get


FOUR = ("SOXL", "SOXX", "QQQ", "SPY")


def test_a_null_last_row_is_filled_from_range_5d(root, cfg):
    waits = []
    m = mock_market()
    res = run(root, cfg, send=True, post=ok_post([]), getter=yahoo(m, null_last=("SOXL",)),
              sleep=waits.append)  # fmt: skip
    assert res["status"] == "BRIEFED" and waits == []  # filled on the first fetch
    out = json.loads(Path(res["json"]).read_text())
    st = out["tickers"]["SOXL"]
    assert st["row_state"] == "filled" and st["filled_source"] == "range_5d"
    frames, manifest = D.load(root)
    dates, c, _ = m["SOXL"]
    last = frames["soxl"].iloc[-1]
    assert frames["soxl"].index[-1].date() == dates[-1]
    assert last["close"] == pytest.approx(c[-1] * 0.98) and last["close_raw"] == pytest.approx(
        c[-1]
    )
    assert manifest["files"]["soxl.csv"]["filled"]["source"] == "range_5d"
    brief = [e for e in livelog.entries(root / livelog.REL) if e["kind"] == "brief"][0]
    assert brief["filled"]["SOXL"]["source"] == "range_5d" and set(brief["filled"]) == {"SOXL"}


def test_range_5d_also_null_then_the_session_is_rebuilt_from_intraday_bars(root, cfg):
    m = mock_market()
    urls = []
    g = yahoo(m, null_last=("SOXL",), null_5d=("SOXL",), urls=urls)
    res = run(root, cfg, send=True, post=ok_post([]), getter=g)
    assert res["status"] == "BRIEFED"
    out = json.loads(Path(res["json"]).read_text())
    assert out["tickers"]["SOXL"]["filled_source"] == "intraday_rebuild"
    tried = out["tickers"]["SOXL"]["fill_tried"]
    assert [t["method"] for t in tried] == ["range_5d", "intraday_rebuild"] and tried[1][
        "bars"
    ] == 78
    frames, _ = D.load(root)
    dates, c, v = m["SOXL"]
    last = frames["soxl"].iloc[-1]
    for col, want in (("open", c[-1] * 0.995), ("high", c[-1] * 1.03), ("low", c[-1] * 0.97)):
        assert last[col] == pytest.approx(want * 0.98)  # previous row's factor (0.98)
    assert last["close"] == pytest.approx(c[-1] * 0.98) and last["volume"] == pytest.approx(v[-1])
    intraday = [u for u in urls if "interval=5m" in u]
    assert len(intraday) == 1 and "includePrePost=false" in intraday[0]
    assert all(u.startswith("https://query1.finance.yahoo.com/") for u in urls)


def test_a_last_bar_off_by_more_than_1_percent_is_refused(root, cfg):
    # record 30 addendum 2: the close is regularMarketPrice, checked within 1% of the last bar
    # (was 0.1% of the rebuilt close)
    g = yahoo(mock_market(), null_last=("SOXL",), null_5d=("SOXL",), rmp_shift=0.0105)
    said = []
    res = run(root, cfg, send=True, post=ok_post([]), getter=g, say=said.append)
    assert res["status"] == "NO_DATA" and res["missing"] == ["SOXL"]
    a = res["fetch_attempts"][-1]["tickers"]["SOXL"]
    assert a["row_state"] == "null" and a["null_columns"] == ["open", "high", "low", "close"]
    assert "regularMarketPrice" in a["fill_tried"][-1]["refused"]
    assert any("행 있음·값 비어 있음" in x and "보완 거부" in x for x in said)
    ok = yahoo(mock_market(), null_last=("SOXL",), null_5d=("SOXL",), rmp_shift=0.009)
    assert run(root, cfg, send=True, post=ok_post([]), getter=ok)["status"] == "BRIEFED"


def test_a_dividend_day_is_not_rebuilt(root, cfg):
    g = yahoo(mock_market(), null_last=("SOXX",), null_5d=("SOXX",), dividend=("SOXX",))
    res = run(root, cfg, send=True, post=ok_post([]), getter=g)
    assert res["status"] == "NO_DATA" and res["missing"] == ["SOXX"]
    refused = res["fetch_attempts"][0]["tickers"]["SOXX"]["fill_tried"][-1]["refused"]
    assert "dividends on that date" in refused


def test_four_null_rows_and_a_complete_vix_are_briefed(root, cfg):
    res = run(root, cfg, send=True, post=ok_post([]), getter=yahoo(mock_market(), null_last=FOUR))
    assert res["status"] == "BRIEFED"
    t = json.loads(Path(res["json"]).read_text())["tickers"]
    assert {s: t[s]["row_state"] for s in t} == {
        **dict.fromkeys(FOUR, "filled"),
        "^VIX": "complete",
    }


def test_a_missing_row_and_a_null_row_are_told_apart(root):
    m = market_where({"SOXL": dt.date(2026, 11, 5)})  # no row at all
    g = yahoo(m, null_last=("SOXX",), null_5d=("SOXX",), rmp_shift=0.02)  # a null, unfillable row
    manifest = D.fetch(root, NOW, get=g)
    st = D.ticker_status(manifest, dt.date(2026, 11, 6))
    assert st["SOXL"]["row_state"] == "missing" and st["SOXL"]["null_columns"] is None
    assert st["SOXX"]["row_state"] == "null" and st["SOXX"]["null_columns"] == [
        "open",
        "high",
        "low",
        "close",
    ]
    assert st["QQQ"]["row_state"] == "complete"
    line = D.describe(st)
    assert (
        "SOXL 마지막 2026-11-05 (행 없음" in line
        and "SOXX 마지막 2026-11-05 (행 있음·값 비어 있음" in line
    )


def test_the_difference_from_the_later_complete_row_is_logged_once(root, cfg):
    d3 = dt.datetime(2026, 11, 3, 22, 30, tzinfo=dt.UTC)
    early = mock_market(last=dt.date(2026, 11, 3))
    g = yahoo(early, null_last=("SOXL",), null_5d=("SOXL",), volume_scale=0.9)
    assert run(root, cfg, now=d3, send=True, post=ok_post([]), getter=g)["status"] == "BRIEFED"
    said = []
    run(root, cfg, send=True, post=ok_post([]), say=said.append)  # 11-06: Yahoo's row is complete
    checks = [e for e in livelog.entries(root / livelog.REL) if e["kind"] == "fill_check"]
    assert len(checks) == 1 and checks[0]["date"] == "2026-11-03" and checks[0]["symbol"] == "SOXL"
    d = checks[0]["relative_diff"]
    assert d["volume"] == pytest.approx(-0.1) and d["close"] == pytest.approx(0, abs=1e-6)
    assert checks[0]["source"] == "intraday_rebuild" and any("보완 값 점검 SOXL" in x for x in said)
    assert livelog.verify(root / livelog.REL) == len(livelog.entries(root / livelog.REL))


def test_quiet_send_logs_everything_but_sends_nothing(root, cfg):
    """--no-telegram: log, JSON and signal file as in a send run (WaveGate and the integrated
    report read them), and no Telegram call, also from the retry run."""

    def no_post(*a, **k):
        raise AssertionError("Telegram was called")

    res = run(root, cfg, send=True, deliver=False, post=no_post)
    assert res["status"] == "BRIEFED" and res["sent"] is False
    assert Path(res["json"]).exists() and Path(res["signal_file"]).exists()
    e = [x for x in livelog.entries(root / livelog.REL) if x["kind"] == "brief"][-1]
    assert e["sent"] is False and e["delivery"] == "integrated_report"
    again = run(root, cfg, send=True, retry=True, use_llm=True, deliver=False, post=no_post)
    assert again["status"] == "ALREADY_BRIEFED"
