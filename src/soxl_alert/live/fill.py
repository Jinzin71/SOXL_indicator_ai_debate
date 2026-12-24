"""Filling an expected-session daily row that Yahoo returned with empty prices (decision record 30
addition and addendum 2).

On 2026-11-10 the daily chart returned the 2026-11-09 row of SOXL, SOXX, QQQ and SPY with null
open/high/low/close (the timestamp was there; ``parse_chart`` dropped the row); on 2026-11-11 the
2026-11-10 SOXL row had only its close null. Only for such a null row on the expected session, in
this fixed order, from the same public chart API with the same honest User-Agent:

1. ``close_from_meta`` (only when the close alone is empty and the volume is there): close = the
   same response's ``meta.regularMarketPrice``, used only when its ``regularMarketTime`` is at or
   after that session's 16:00 ET close and before the next session's 09:30 ET open, the price lies
   within the row's low~high, and no dividend or split falls on that date. Open, high, low and
   volume are the row's own.
2. ``range_5d``: the same symbol with ``range=5d&interval=1d``; its row for that date is used if
   it is complete.
3. ``intraday_rebuild``: that date's regular-session 5-minute bars (09:30-16:00 ET,
   ``includePrePost=false``) folded into one daily bar (open = first open, high = max, low = min,
   volume = sum) with close = ``meta.regularMarketPrice`` (the official close is the closing
   auction price, which the last 5-minute bar can miss), used only when the response's
   ``regularMarketTime`` is that date, the price lies within the rebuilt low~high and within 1% of
   the last bar's close, and no dividend or split falls on that date.
4. Otherwise nothing is filled (the caller refetches and, failing that, writes ``no_data``).

The adjustment factor is the previous complete row's adjusted / raw close. Yahoo's chart API has
no official documentation; 5-minute bars are a commonly accepted intraday interval of the same
endpoint the daily request uses.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import urllib.parse
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from soxl_alert.data import calendar as cal

ET = ZoneInfo("America/New_York")
LAST_BAR_TOLERANCE = 0.01  # meta.regularMarketPrice vs the last 5-minute bar's close
INTRADAY_INTERVAL = "5m"
OPEN_ET, CLOSE_ET = dt.time(9, 30), dt.time(16, 0)
OHLC = ("open", "high", "low", "close")


def _result(payload: bytes) -> dict:
    return json.loads(payload)["chart"]["result"][0]


def _tz(res: dict) -> ZoneInfo:
    return ZoneInfo(res.get("meta", {}).get("exchangeTimezoneName", "America/New_York"))


def null_rows(payload: bytes) -> list[dict]:
    """Rows whose timestamp is there but some of open/high/low/close is empty."""
    res = _result(payload)
    tz = _tz(res)
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(res.get("timestamp") or []):
        cols = [c for c in OHLC if (q.get(c) or [None] * (i + 1))[i] is None]
        if cols:
            day = dt.datetime.fromtimestamp(t, dt.UTC).astimezone(tz).date()
            out.append({"date": str(day), "null_columns": cols})
    return out


def url_range(symbol: str, host: str, span: str = "5d") -> str:
    q = urllib.parse.urlencode(
        {
            "range": span,
            "interval": "1d",
            "includeAdjustedClose": "true",
            "events": "div|split",
        }
    )
    return f"https://{host}/v8/finance/chart/{urllib.parse.quote(symbol)}?{q}"


def url_intraday(symbol: str, day: dt.date, host: str) -> str:
    p1 = int(dt.datetime.combine(day, OPEN_ET, ET).timestamp())
    p2 = int(dt.datetime.combine(day, CLOSE_ET, ET).timestamp()) + 60
    q = urllib.parse.urlencode(
        {
            "period1": p1,
            "period2": p2,
            "interval": INTRADAY_INTERVAL,
            "includePrePost": "false",
            "events": "div|split",
        }
    )
    return f"https://{host}/v8/finance/chart/{urllib.parse.quote(symbol)}?{q}"


def events_on(payload: bytes, day: dt.date) -> list[str]:
    """Dividend / split events dated ``day`` in a chart response."""
    res = _result(payload)
    tz = _tz(res)
    out = []
    for kind in ("dividends", "splits"):
        for ev in ((res.get("events") or {}).get(kind) or {}).values():
            t = ev.get("date")
            if t is not None and dt.datetime.fromtimestamp(t, dt.UTC).astimezone(tz).date() == day:
                out.append(kind)
    return out


def from_range(payload: bytes, day: dt.date) -> dict | None:
    """The complete daily row for ``day`` from a range response (adjusted as the main fetch)."""
    from soxl_alert.live.data import parse_chart

    df = parse_chart(payload)
    ts = pd.Timestamp(day)
    if ts not in df.index:
        return None
    r = df.loc[ts]
    return {k: float(r[k]) for k in (*OHLC, "volume", "close_raw")}


def rebuild(payload: bytes, day: dt.date, factor: float) -> tuple[dict | None, dict]:
    """One daily bar from ``day``'s regular-session intraday bars, with the checks."""
    res = _result(payload)
    meta = res.get("meta", {})
    q = res["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(res.get("timestamp") or []):
        at = dt.datetime.fromtimestamp(t, dt.UTC).astimezone(ET)
        vals = [(q.get(c) or [None] * (i + 1))[i] for c in OHLC]
        if at.date() == day and OPEN_ET <= at.time() < CLOSE_ET and None not in vals:
            v = (q.get("volume") or [None] * (i + 1))[i]
            bars.append((*vals, 0.0 if v is None else float(v)))
    info = {"bars": len(bars), "interval": INTRADAY_INTERVAL}
    if not bars:
        return None, info | {"refused": "no regular-session bars"}
    raw = {
        "open": bars[0][0],
        "high": max(b[1] for b in bars),
        "low": min(b[2] for b in bars),
        "close": bars[-1][3],
        "volume": sum(b[4] for b in bars),
    }
    rmt, rmp = meta.get("regularMarketTime"), meta.get("regularMarketPrice")
    info["regular_market_price"] = rmp
    info["last_bar_close"] = raw["close"]
    if rmt is None or dt.datetime.fromtimestamp(rmt, dt.UTC).astimezone(ET).date() != day:
        return None, info | {"refused": "regularMarketTime is not that session"}
    if rmp is None or not np.isfinite(rmp) or rmp <= 0:
        return None, info | {"refused": "no regularMarketPrice"}
    info["close_diff"] = raw["close"] / rmp - 1
    if not raw["low"] <= rmp <= raw["high"]:
        return None, info | {"refused": "regularMarketPrice outside the rebuilt low~high"}
    if abs(info["close_diff"]) > LAST_BAR_TOLERANCE:
        return None, info | {"refused": f"regularMarketPrice differs from the last bar's close "
                                         f"by more than {LAST_BAR_TOLERANCE:.1%}"}  # fmt: skip
    ev = events_on(payload, day)
    if ev:
        return None, info | {"refused": f"{'/'.join(ev)} on that date"}
    if not np.isfinite(factor) or factor <= 0:
        return None, info | {"refused": "no adjustment factor from the previous row"}
    raw["close"] = float(rmp)
    row = {c: float(raw[c] * factor) for c in OHLC}
    row |= {"volume": float(raw["volume"]), "close_raw": float(rmp)}
    return row, info | {"adjustment_factor": factor}


def _next_open(day: dt.date) -> dt.datetime:
    d = day + dt.timedelta(days=1)
    while not cal.is_session(d):
        d += dt.timedelta(days=1)
    return dt.datetime.combine(d, OPEN_ET, ET)


def null_columns_on(payload: bytes, day: dt.date) -> list[str] | None:
    """The empty price columns of ``day``'s row in a chart response (None: no such row)."""
    return next((r["null_columns"] for r in null_rows(payload) if r["date"] == str(day)), None)


def from_meta(payload: bytes, day: dt.date, factor: float) -> tuple[dict | None, dict]:
    """``day``'s row with only the close empty, its close taken from the response's meta."""
    res = _result(payload)
    tz = _tz(res)
    meta = res.get("meta", {})
    q = res["indicators"]["quote"][0]
    rmt, rmp = meta.get("regularMarketTime"), meta.get("regularMarketPrice")
    info = {
        "regular_market_price": rmp,
        "regular_market_time": None
        if rmt is None
        else dt.datetime.fromtimestamp(rmt, dt.UTC).isoformat(),
    }
    i = next(
        (
            k
            for k, t in enumerate(res.get("timestamp") or [])
            if dt.datetime.fromtimestamp(t, dt.UTC).astimezone(tz).date() == day
        ),
        None,
    )
    if i is None:
        return None, info | {"refused": "no row for that date"}
    vals = {c: (q.get(c) or [None] * (i + 1))[i] for c in (*OHLC, "volume")}
    if vals["volume"] is None:
        return None, info | {"refused": "volume is empty too"}
    if rmt is None:
        return None, info | {"refused": "no regularMarketTime"}
    at = dt.datetime.fromtimestamp(rmt, dt.UTC).astimezone(ET)
    if at < dt.datetime.combine(day, CLOSE_ET, ET):
        return None, info | {"refused": "regularMarketTime is before the 16:00 ET close"}
    if at >= _next_open(day):
        return None, info | {"refused": "regularMarketTime is at or after the next session's open"}
    if rmp is None or not np.isfinite(rmp) or rmp <= 0:
        return None, info | {"refused": "no regularMarketPrice"}
    ev = events_on(payload, day)
    if ev:
        return None, info | {"refused": f"{'/'.join(ev)} on that date"}
    if not vals["low"] <= rmp <= vals["high"]:
        return None, info | {"refused": "regularMarketPrice outside the row's low~high"}
    if not np.isfinite(factor) or factor <= 0:
        return None, info | {"refused": "no adjustment factor from the previous row"}
    raw = {"open": vals["open"], "high": vals["high"], "low": vals["low"], "close": float(rmp)}
    row = {c: float(raw[c] * factor) for c in OHLC}
    row |= {"volume": float(vals["volume"]), "close_raw": float(rmp)}
    return row, info | {"adjustment_factor": factor}


def fill(symbol, day, prev: pd.Series, host, get_with_retry, get, sleep=time.sleep, payload=None):
    """(row or None, record) for ``symbol``'s null row on ``day``, in the fixed order;
    ``payload`` is the main daily response (for ``close_from_meta`` and its events)."""
    record = {"date": str(day), "source": None, "tried": []}
    factor = float(prev["close"] / prev["close_raw"]) if prev is not None else float("nan")
    if payload is not None and null_columns_on(payload, day) == ["close"]:
        row, info = from_meta(payload, day, factor)
        record["tried"].append({"method": "close_from_meta", "ok": row is not None, **info})
        if row is not None:
            return row, record | {"source": "close_from_meta", "values": row}
    p5 = get_with_retry(url_range(symbol, host), get, sleep)
    row = from_range(p5, day)
    record["tried"].append({"method": "range_5d", "ok": row is not None})
    if row is not None:
        return row, record | {"source": "range_5d", "values": row}
    pi = get_with_retry(url_intraday(symbol, day, host), get, sleep)
    ev_other = sorted(set(events_on(p5, day)) | set(events_on(payload, day) if payload else []))
    row, info = rebuild(pi, day, factor)
    if row is not None and ev_other:
        row, info = None, info | {"refused": f"{'/'.join(ev_other)} on that date (daily events)"}
    record["tried"].append({"method": "intraday_rebuild", "ok": row is not None, **info})
    if row is None:
        return None, record
    return row, record | {"source": "intraday_rebuild", "values": row}


def fill_past(symbol, df: pd.DataFrame, days: list, host, get_with_retry, get, sleep=time.sleep):
    """``df`` with the rows of earlier sessions that the main response left out, taken from a
    range response (record 30 addendum 3), and ``{date: source}``. No intraday rebuild: its
    checks need the response's regularMarketTime to be that day. A failed request fills nothing."""
    filled, left = {}, list(days)
    for span in ("5d", "1mo"):
        if not left:
            break
        try:
            payload = get_with_retry(url_range(symbol, host, span), get, sleep)
            rows = {day: from_range(payload, day) for day in left}
        except (OSError, ValueError, KeyError, RuntimeError):
            continue
        for day, row in rows.items():
            if row is None:
                continue
            add = pd.DataFrame([row], index=pd.DatetimeIndex([pd.Timestamp(day)], name="date"))
            df = pd.concat([df, add[df.columns]]).sort_index()
            filled[str(day)] = f"range_{span}"
            left.remove(day)
    return df, filled
