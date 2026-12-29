"""Live inputs from public endpoints (no API keys).

- FRED: Nasdaq Composite, S&P 500, 10y Treasury yield (published with a lag of about a day).
- WTI: Yahoo front-month futures (CL=F) daily closes (an empty latest close is taken from the
  quote); the FRED spot price, which lags several days, only when Yahoo cannot be read or is older.
- Cboe VIX daily history CSV (FRED VIXCLS as fallback).
- FRED graph CSV: ICE BofA US High Yield OAS, total and by rating (BB, B, CCC & lower), in %.
- Cboe futures daily settlement CSV: monthly VX futures (term structure).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

USER_AGENT = "market-risk-check/1.0 (personal daily report; GitHub Actions)"
# Yahoo answered 429 to the plain agent name about 4 times in 10 and not once to this form
# (15 requests each, 2026-12-29); it still says who is asking.
YAHOO_USER_AGENT = "Mozilla/5.0 (compatible; market-risk-check/1.0; personal daily report)"
TIMEOUT_S = 30

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={ids}"
CBOE_VX = "https://www-api.cboe.com/us/futures/market_statistics/settlement/csv?dt={day}"

CBOE_VIX = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
# Cboe's daily index history files (same-day closes); the SPX file is tried, FRED is the fallback.
CBOE_HISTORY = {
    "vix": CBOE_VIX,
    "spx": "https://cdn.cboe.com/api/global/us_indices/daily_prices/SPX_History.csv",
}
QUOTES = {
    "nasdaq": "NASDAQCOM",
    "spx": "SP500",
    "wti": "DCOILWTICO",
    "ust10": "DGS10",
    "vix": "VIXCLS",
}
OAS = {
    "hy": "BAMLH0A0HYM2",
    "bb": "BAMLH0A1HYBB",
    "b": "BAMLH0A2HYB",
    "ccc": "BAMLH0A3HYC",
}
WTI_FUTURES = "https://{host}.finance.yahoo.com/v8/finance/chart/CL=F?range=3mo&interval=1d"
NEW_YORK = ZoneInfo("America/New_York")
GLOBEX_CLOSE, GLOBEX_OPEN = dt.time(17), dt.time(18)  # CME crude, New York time
MONTHLY_VX = re.compile(r"^VX/([FGHJKMNQUVXZ])(\d)$")


def http_get(url: str, timeout: float = TIMEOUT_S, accept: str = "*/*") -> bytes:
    agent = YAHOO_USER_AGENT if ".finance.yahoo.com/" in url else USER_AGENT
    req = urllib.request.Request(url, headers={"User-Agent": agent, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https hosts)
        return r.read()


RETRY_WAITS_S = (5, 15, 30, 60, 90)  # FRED answered 403 intermittently (2026-12-19)


def _retry(url: str, get=http_get, waits=RETRY_WAITS_S, sleep=time.sleep) -> bytes:
    last: Exception | None = None
    for i in range(len(waits) + 1):
        try:
            return get(url)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            if i < len(waits):
                sleep(waits[i])
    code = getattr(last, "code", None)
    raise RuntimeError(f"GET failed: {url.split('?')[0]}: {type(last).__name__} {code or ''}")


# --- FRED ------------------------------------------------------------------------------------


def parse_fred(payload: bytes) -> dict[str, list[tuple[dt.date, float]]]:
    rows = list(csv.reader(io.StringIO(payload.decode("utf-8"))))
    header, body = rows[0], rows[1:]
    out: dict[str, list[tuple[dt.date, float]]] = {h: [] for h in header[1:]}
    for r in body:
        if not r:
            continue
        day = dt.date.fromisoformat(r[0])
        for h, v in zip(header[1:], r[1:], strict=False):
            if v not in ("", "."):
                out[h].append((day, float(v)))
    return out


FRED_API = (
    "https://api.stlouisfed.org/fred/series/observations?series_id={sid}&file_type=json"
    "&api_key={key}"
)


def parse_fred_api(payload: bytes) -> list[tuple[dt.date, float]]:
    obs = json.loads(payload).get("observations", [])
    return [
        (dt.date.fromisoformat(o["date"]), float(o["value"]))
        for o in obs
        if o.get("value") not in (None, "", ".")
    ]


def fred_series(sid: str, start: dt.date | None = None, get=http_get, env=None):
    """FRED graph CSV; with FRED_API_KEY set, the official API is tried first."""
    key = (env if env is not None else os.environ).get("FRED_API_KEY", "")
    raw = None
    if key:
        try:
            raw = parse_fred_api(_retry(FRED_API.format(sid=sid, key=key), get, waits=(5, 15)))
        except RuntimeError:
            raw = None
    if raw is None:
        raw = parse_fred(_retry(FRED.format(ids=sid), get)).get(sid, [])
    return [(d, v) for d, v in raw if start is None or d >= start]


def parse_cboe_vix(payload: bytes) -> list[tuple[dt.date, float]]:
    out = []
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))):
        try:
            m, d, y = (int(x) for x in row["DATE"].split("/"))
            close = row.get("CLOSE") or list(row.values())[-1]
            out.append((dt.date(y, m, d), float(close)))
        except (KeyError, ValueError):
            continue
    return sorted(out)


def series(key: str, start: dt.date, get=http_get) -> tuple[list[tuple[dt.date, float]], str]:
    """Daily closes for one input: Cboe history first where listed, else FRED."""
    cboe: list[tuple[dt.date, float]] = []
    if key in CBOE_HISTORY:
        try:
            raw = _retry(CBOE_HISTORY[key], get, waits=(5, 15))
            cboe = [x for x in parse_cboe_vix(raw) if x[0] >= start]
        except Exception:  # noqa: BLE001 (fall back to FRED)
            cboe = []
    try:
        fred = fred_series(QUOTES[key], start, get)
    except RuntimeError:
        if cboe:
            return cboe, "Cboe"
        raise
    # the fresher of the two (a stale Cboe file must not win)
    if cboe and (not fred or cboe[-1][0] >= fred[-1][0]):
        return cboe, "Cboe"
    return fred, "FRED"


def _trade_date(stamp: int) -> dt.date:
    at = dt.datetime.fromtimestamp(stamp, NEW_YORK)
    return at.date() + dt.timedelta(days=at.time() >= GLOBEX_OPEN)


def parse_wti_futures(payload: bytes, now: dt.datetime) -> list[tuple[dt.date, float]]:
    """Closes of finished trade dates only.

    Daily rows are stamped at New York midnight; the running session is one extra row stamped
    with its last trade, which after 18:00 already belongs to the next trade date.

    In the New York evening Yahoo can send the day that just finished with an empty close
    (2026-12-28). The quote then already describes the next session, so its price minus its
    change is that day's settlement.
    """
    res = json.loads(payload)["chart"]["result"][0]
    local = now.astimezone(NEW_YORK)
    done = local.date() if local.time() >= GLOBEX_CLOSE else local.date() - dt.timedelta(days=1)
    out: dict[dt.date, float] = {}
    days = [_trade_date(stamp) for stamp in res["timestamp"]]
    closes = res["indicators"]["quote"][0]["close"]
    for day, close in zip(days, closes, strict=True):
        if close is not None and day <= done:
            out[day] = float(close)  # a later row of the same trade date is its newer value
    last = max((d for d in days if d <= done), default=None)
    meta = res.get("meta") or {}
    price, change = meta.get("regularMarketPrice"), meta.get("fulldayChange")
    quoted = meta.get("regularMarketTime")
    if last and last not in out and None not in (price, change, quoted):
        # only when the quote belongs to the very next session in the chart
        if {d for d in days if d > last} == {_trade_date(quoted)}:
            out[last] = round(price - change, 2)
    return sorted(out.items())


def wti_series(
    start: dt.date, now: dt.datetime, get=http_get, sleep=time.sleep
) -> tuple[list[tuple[dt.date, float]], str]:
    """WTI closes: front-month futures, else (or when those are older) the FRED spot price."""
    futures: list[tuple[dt.date, float]] = []
    for host in ("query1", "query2"):
        try:
            raw = _retry(WTI_FUTURES.format(host=host), get, waits=(2, 5), sleep=sleep)
            futures = [x for x in parse_wti_futures(raw, now) if x[0] >= start]
        except Exception:  # noqa: BLE001 (the other host, then FRED)
            continue
        if len(futures) >= 2:
            break
    try:
        spot = fred_series(QUOTES["wti"], start, get)
    except RuntimeError:
        if len(futures) >= 2:
            return futures, "Yahoo"
        raise
    if len(futures) >= 2 and (not spot or futures[-1][0] >= spot[-1][0]):
        return futures, "Yahoo"
    return spot, "FRED"


def fred_oas(start: dt.date, get=http_get) -> dict[str, list[tuple[dt.date, float]]]:
    # One series per request and no cosd: the multi-series / date-filtered form answered 403
    # from the cloud runner (2026-12-19 test run); the plain single-series CSV answered 200.
    out = {}
    for k, sid in OAS.items():
        out[k] = fred_series(sid, start, get)
    return out


# --- Cboe VX ---------------------------------------------------------------------------------


def _col(row: dict, *words: str) -> str | None:
    for k, v in row.items():
        kl = (k or "").strip().lower()
        if all(w in kl for w in words):
            return (v or "").strip()
    return None


def parse_vx(payload: bytes) -> list[tuple[str, dt.date, float]]:
    """Monthly VX futures as (symbol, expiration, settlement), nearest expiration first."""
    text = payload.decode("utf-8-sig")
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        sym = _col(row, "symbol") or ""
        if not MONTHLY_VX.match(sym):
            continue
        exp = _col(row, "expir")
        price = _col(row, "price") or _col(row, "settle")
        if not exp or not price:
            continue
        try:
            out.append((sym, dt.date.fromisoformat(exp[:10]), float(price)))
        except ValueError:
            continue
    return sorted(out, key=lambda x: x[1])


CBOE_VX_PAGE = "https://www.cboe.com/us/futures/market_statistics/settlement/"
_PAGE_DAY = re.compile(r"Settlement Prices for (\d{4}-\d{2}-\d{2})")
_PAGE_ROW = re.compile(r"(VX/[FGHJKMNQUVXZ]\d)\s*-\s*(\d{4}-\d{2}-\d{2})\s*\|?\s*([\d.]+)")


def parse_vx_page(payload: bytes) -> dict[dt.date, list[tuple[str, dt.date, float]]]:
    """Fallback: the public settlement page (latest two sessions), tags stripped."""
    text = re.sub(r"<[^>]+>", " ", payload.decode("utf-8", "replace"))
    text = re.sub(r"\s+", " ", text)
    out: dict[dt.date, list] = {}
    parts = _PAGE_DAY.split(text)
    for day, body in zip(parts[1::2], parts[2::2], strict=False):
        body = body.split("VXM ")[0]
        rows = [(s, dt.date.fromisoformat(e), float(p)) for s, e, p in _PAGE_ROW.findall(body)]
        if rows:
            out.setdefault(dt.date.fromisoformat(day), sorted(rows, key=lambda x: x[1]))
    return out


def vx_curve(day: dt.date, get=http_get) -> list[tuple[str, dt.date, float]]:
    return parse_vx(_retry(CBOE_VX.format(day=day.isoformat()), get))


def second_month(curve: list[tuple[str, dt.date, float]], session: dt.date):
    """The second monthly contract still trading after ``session`` (front = first)."""
    live = [c for c in curve if c[1] > session]
    return live[1] if len(live) >= 2 else None
