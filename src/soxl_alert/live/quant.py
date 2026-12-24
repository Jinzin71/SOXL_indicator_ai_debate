"""Today's T7 alert from live bars, scored by the exported frozen parameters (no fit), through the
alert engine's own scoring (``alerting.engine.score_features``), plus the facts the four roles see.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from soxl_alert.alerting import engine as EN
from soxl_alert.data import calendar as cal
from soxl_alert.features.build import build_features
from soxl_alert.indicators.suite import chart_indicators
from soxl_alert.live import guard
from soxl_alert.live.params import CARD, FrozenT7

FIXED_NOTES = (
    "확률은 보정되지 않았다. 경보 단계로만 본다",
    "방향(급등/급락) 정보 없음",
    "경보 시 큰 움직임은 대략 열에 3~4번, 큰 움직임의 약 70%는 경보 없이 온다(2024~2026 백테스트)",
    "매매 지시 아님",
    # decision record 33 (live-v6: usual interpretation allowed in the commentary)
    "이 프로젝트 백테스트(Phase 5, S2~S4)에서 보조지표의 방향 해석은 예측력이 확인되지 않았다.",
)
BACKTEST_2024_2026 = {
    "source": "reports/phase8c_f_walkforward_report.md section 6 (T7 frozen card, 2024-01-02.."
    "2026-10-29; reproduction of T7's registered evaluation period, not new evidence)",
    "alert_rate": 0.0845,
    "precision": 0.4333,
    "recall": 0.2708,
    "base_rate": 0.1352,
}
BACKTEST_PERIOD = {"start_year": 2024, "end_year": 2026}


def card(root: Path) -> dict:
    return json.loads((Path(root) / CARD).read_text(encoding="utf-8"))


def features(frames: dict[str, pd.DataFrame], cfg: dict) -> pd.DataFrame:
    soxl = frames["soxl"][["open", "high", "low", "close", "volume"]]
    aux = {k: frames[k] for k in ("soxx", "qqq", "spy", "vix") if k in frames}
    feats, _, _ = build_features(soxl, aux, cfg["indicators"]["chart"])
    return feats


def alert(root: Path, cfg: dict, frames: dict, as_of) -> dict:
    """The master-plan section 9 output for ``as_of`` (inside a live session)."""
    if not guard.active():
        raise guard.LiveDataMisuse("live scoring runs inside guard.live_session()")
    c = card(root)
    model = FrozenT7.load(root)
    as_ts = pd.Timestamp(as_of)
    feats = features(frames, cfg)
    feats = feats.loc[feats.index <= as_ts]
    out = EN.new_output(c, cfg, as_of)
    out = EN.score_features(out, c, model, feats, as_ts, cfg)
    out["validation_snapshot"] = BACKTEST_2024_2026
    out["fixed_notes"] = list(FIXED_NOTES)
    out["thresholds"] = c["thresholds"]["model"]
    return out


def _r(v, n=4):
    return (
        None if v is None or (isinstance(v, float) and not math.isfinite(v)) else round(float(v), n)
    )


def facts(cfg: dict, frames: dict, as_of, alert_out: dict) -> dict:
    """The day's numbers given to the roles (and nothing else)."""
    as_ts = pd.Timestamp(as_of)
    soxl = frames["soxl"].loc[lambda d: d.index <= as_ts]
    ind = chart_indicators(soxl, cfg["indicators"]["chart"], cfg["indicators"]["warmup_sessions"])
    row, prev = ind.iloc[-1], ind.iloc[-2]
    c = soxl["close"]
    # no one-day change across a session without a row (record 30 addendum 3)
    one_day = len(cal.sessions(c.index[-2].date(), as_ts.date())) == 2
    tech = {
        "close": _r(c.iloc[-1], 2),
        "change_pct_1d": _r((c.iloc[-1] / c.iloc[-2] - 1) * 100, 2) if one_day else None,
        "e_upper": _r(row["e_upper"], 2),
        "e_center": _r(row["e_center"], 2),
        "e_lower": _r(row["e_lower"], 2),
        "rsi": _r(row["rsi"], 2),
        "rsi_signal": _r(row["rsi_signal"], 2),
        "rsi_prev": _r(prev["rsi"], 2),
        "sto_k": _r(row.get("sto_k"), 2),
        "sto_d": _r(row.get("sto_d"), 2),
        "ma_5": _r(row["ma_5"], 2),
        "ma_20": _r(row["ma_20"], 2),
    }
    h = alert_out["horizons"]["3d"]
    # The LLM sees the stage, never the raw score or the thresholds (decision record 28): those
    # stay in the alert JSON and the live log. Periods are values, not parts of key names.
    quant = {
        "stage": h.get("status"),
        "backtest_period": dict(BACKTEST_PERIOD),
        "backtest_precision": BACKTEST_2024_2026["precision"],
        "backtest_alert_rate": BACKTEST_2024_2026["alert_rate"],
        "backtest_recall": BACKTEST_2024_2026["recall"],
    }
    if isinstance(alert_out.get("top_features"), list):
        quant["top_features"] = alert_out["top_features"]
    vix = frames.get("vix")
    regime = dict(alert_out.get("regime") or {})
    if vix is not None and len(vix.loc[vix.index <= as_ts]):
        v = vix.loc[vix.index <= as_ts, "close"]
        regime["vix"] = _r(v.iloc[-1], 2)
        regime["vix_rank_252"] = _r((v.iloc[-252:] <= v.iloc[-1]).mean())
    for k in ("spy", "qqq", "soxx"):
        f = frames.get(k)
        if f is not None and len(f.loc[f.index <= as_ts]) >= 200:
            cc = f.loc[f.index <= as_ts, "close"]
            regime[f"{k}_vs_ma200_pct"] = _r((cc.iloc[-1] / cc.iloc[-200:].mean() - 1) * 100, 2)
    rv = soxl["close"].pipe(np.log).diff().iloc[-20:].std() * math.sqrt(252)
    regime["soxl_rv_20"] = _r(rv)
    return {"as_of": str(as_ts.date()), "technical": tech, "quant": quant, "regime": regime}


def vol_ranks(cfg: dict, frames: dict, as_of) -> pd.Series:
    """rv_20_rank_252 (the Phase 6 volatility rank) of every live bar up to ``as_of``."""
    f = features(frames, cfg)
    return f.loc[f.index <= pd.Timestamp(as_of), "rv_20_rank_252"]


def vol_rank(cfg: dict, frames: dict, as_of, ranks: pd.Series | None = None) -> float | None:
    """Today's rv_20_rank_252 from the live bars."""
    as_ts = pd.Timestamp(as_of)
    r = vol_ranks(cfg, frames, as_of) if ranks is None else ranks
    if as_ts not in r.index or pd.isna(r.loc[as_ts]):
        return None
    return float(r.loc[as_ts])


T7_LABEL = ("barrier_vol", 3, "any")


def barrier(soxl: pd.DataFrame, scenarios, as_of) -> dict | None:
    """Today's T7 label barriers (decision record 27), by the label code itself
    (``labels.events.threshold_series``): width = k x sigma_20 x sqrt(h) of the closes up to
    ``as_of``; up barrier close x (1 + width), down barrier close x (1 - width). Descriptive only:
    never used for the stage."""
    from soxl_alert.labels.events import threshold_series

    guard.allow_descriptive("t7_barrier_width", soxl)
    sc = next(x for x in scenarios if x.name == T7_LABEL[0])
    c = soxl.loc[soxl.index <= pd.Timestamp(as_of), "close"]
    thr = threshold_series(c, sc, T7_LABEL[1])
    if not len(thr) or pd.isna(thr.iloc[-1]):
        return None
    w = float(thr.iloc[-1])
    close = float(c.iloc[-1])
    up_level, down_level = close * (1 + w), close * (1 - w)
    return {
        "label": "barrier_vol, 3, any",
        "k": sc.vol_k,
        "vol_window": sc.vol_window,
        "horizon": T7_LABEL[1],
        "up_pct": round(100 * (up_level / close - 1), 1),
        "down_pct": round(100 * (down_level / close - 1), 1),
        "up_level": round(up_level, 2),
        "down_level": round(down_level, 2),
        "role": "descriptive",
    }
