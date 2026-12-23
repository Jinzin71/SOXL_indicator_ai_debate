"""SOXL overheating check: the day's own move, distance from the 5- and 20-day averages, how heavy
the volume was, and where SOXX (the unleveraged sector ETF) stands against its own 200-day average.

Computed here from daily bars (the SOXL briefing logs no volume). There is no "overheated"
threshold: today's move and distance from the 5-day average are compared with their own past year.
"""

from __future__ import annotations

import datetime as dt
import json

from market_risk import fetch

URL = "https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}?range=2y&interval=1d"
YEAR = 252
LONG = 200
SHARP_PCT = 20  # a gap this rare over the past year is called a sharp move
DAY_SHARP_PCT = 10  # the same for a one-day move; daily moves are noisier, so the bar is stricter
VOLUME_DAYS = 5


def parse_chart(payload: bytes | str) -> list[dict]:
    """Yahoo chart response -> [{date, close, volume}], dividends and splits adjusted."""
    res = json.loads(payload)["chart"]["result"][0]
    offset = res["meta"].get("gmtoffset", -18000)
    quote = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or quote["close"]
    return [
        {
            "date": dt.datetime.fromtimestamp(t + offset, dt.UTC).date().isoformat(),
            "close": a,
            "volume": v,
        }
        for t, a, v in zip(res["timestamp"], adj, quote["volume"], strict=True)
        if a is not None and v
    ]


def download(symbol: str = "SOXL", get=fetch.http_get) -> list[dict]:
    errors = []
    for host in ("query1", "query2"):
        try:
            return parse_chart(get(URL.format(host=host, symbol=symbol)))
        except Exception as exc:  # noqa: BLE001 - the other host is tried, then reported
            errors.append(f"{host}: {type(exc).__name__}: {exc}")
    raise RuntimeError(f"{symbol} daily bars unavailable: " + "; ".join(errors))


def _rarer(values: list[float]) -> int | None:
    """Share (%) of the past year's sessions that went even further the way of the last value."""
    now, past = values[-1], values[-YEAR - 1 : -1]
    if len(past) < YEAR // 2:
        return None
    return round(100 * sum((v > now) if now >= 0 else (v < now) for v in past) / len(past))


def check(bars: list[dict], as_of: str, brief_close: float | None = None) -> dict:
    """The numbers for the session ``as_of``; raises if the bars do not cover it."""
    rows = sorted((b for b in bars if b["date"] <= as_of), key=lambda b: b["date"])
    if not rows or rows[-1]["date"] != as_of:
        raise RuntimeError(f"SOXL daily bars do not reach {as_of}")
    closes = [float(b["close"]) for b in rows]
    if brief_close and abs(closes[-1] / brief_close - 1) > 0.005:
        raise RuntimeError(f"SOXL close {closes[-1]:.2f} differs from the brief {brief_close:.2f}")
    if len(rows) < 20:
        raise RuntimeError("fewer than 20 SOXL daily bars")

    def mean(n: int, end: int) -> float:
        return sum(closes[end - n : end]) / n

    gaps = [closes[i - 1] / mean(5, i) - 1 for i in range(5, len(closes) + 1)]
    moves = [b / a - 1 for a, b in zip(closes, closes[1:], strict=False)]
    before = [float(b["volume"]) for b in rows[-VOLUME_DAYS - 1 : -1]]
    return {
        "ma5": round(mean(5, len(closes)), 2),
        "ma20": round(mean(20, len(closes)), 2),
        "gap5_pct": round(gaps[-1] * 100, 2),
        "gap20_pct": round((closes[-1] / mean(20, len(closes)) - 1) * 100, 2),
        "rarer_pct": _rarer(gaps),
        "day_pct": round(moves[-1] * 100, 2),
        "day_rarer_pct": _rarer(moves),
        "volume_ratio": round(float(rows[-1]["volume"]) / (sum(before) / len(before)), 2),
    }


def long_trend(bars: list[dict], as_of: str) -> dict:
    """SOXX close against its 200-day average on the session ``as_of``."""
    rows = sorted((b for b in bars if b["date"] <= as_of), key=lambda b: b["date"])
    if not rows or rows[-1]["date"] != as_of:
        raise RuntimeError(f"SOXX daily bars do not reach {as_of}")
    if len(rows) < LONG:
        raise RuntimeError(f"fewer than {LONG} SOXX daily bars")
    close = float(rows[-1]["close"])
    ma = sum(float(b["close"]) for b in rows[-LONG:]) / LONG
    return {
        "close": round(close, 2),
        "ma200": round(ma, 2),
        "gap_pct": round((close / ma - 1) * 100, 2),
    }


def sharp(h: dict) -> str | None:
    """ "단기 급등" / "단기 급락" when the 5-day gap is rare for SOXL itself."""
    if h["rarer_pct"] is None or h["rarer_pct"] > SHARP_PCT:
        return None
    return "단기 급등" if h["gap5_pct"] >= 0 else "단기 급락"


def day_sharp(h: dict) -> str | None:
    """ "하루 급등" / "하루 급락" when the one-day move itself is rare for SOXL."""
    if h["day_rarer_pct"] is None or h["day_rarer_pct"] > DAY_SHARP_PCT:
        return None
    return "하루 급등" if h["day_pct"] >= 0 else "하루 급락"
