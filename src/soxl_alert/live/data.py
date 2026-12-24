"""Live daily bars (role ``live``, ``data/live/``, Git-excluded; decision record 23-1).

Source: Yahoo Finance's public daily chart endpoint, the vendor of the development store, with the
same adjustment basis: OHLC scaled by adjclose/close (split- and dividend-adjusted as of the
retrieval), ``close_raw`` = the as-traded close. No API key. Every file written gets a manifest
entry in ``data/live/manifest.json`` (source, retrieval UTC, time zone, adjustment, SHA-256).
These frames are marked live (``guard.mark_live``) and serve inference and live-log scoring only.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from soxl_alert.data import calendar as cal
from soxl_alert.live import fill as FL
from soxl_alert.live import guard

LIVE_DIR = guard.LIVE_DIR
MANIFEST = LIVE_DIR / "manifest.json"
REFERENCE = Path("models/live/reference_closes.json")
SYMBOLS = {"soxl": "SOXL", "soxx": "SOXX", "qqq": "QQQ", "spy": "SPY", "vix": "^VIX"}
SOURCE = "Yahoo Finance chart API (query1.finance.yahoo.com/v8/finance/chart), interval 1d"
ADJUSTMENT = (
    "Yahoo split- and dividend-adjusted OHLC (OHLC x adjclose/close) as of retrieved_at; "
    "close_raw is the as-traded close (same basis as data/store_manifest.json)"
)
USER_AGENT = "soxl-alert/0.1 (personal research briefing)"
ET = ZoneInfo("America/New_York")
SETTLE_MINUTES = 15  # a session's bar is final this long after the 16:00 close
# Sessions fetched (decision record 26): 756 recent rows + 1 (today) + 272 (rv_20_rank_252: 21
# bars for rv_20, 252 for the rank) + 130 warm-up = 1,159, plus 41 spare. T7's ten features are
# fixed-length windows, so the longer history does not change the T7 score.
RECENT_ROWS = 756
RANK_BARS = 272
WARMUP_BARS = 130
HISTORY_SESSIONS = 1200
assert HISTORY_SESSIONS >= RECENT_ROWS + 1 + RANK_BARS + WARMUP_BARS
OVERLAP_TOLERANCE = 0.005  # relative, on the as-traded close
# Earlier sessions checked for a row that is not there (record 30 addendum 3): the window the
# QQQ bear alert needs complete (bear_alert.LOOKBACK).
GAP_SESSIONS = 65
RETRIES = 3  # on HTTP 429 or 5xx only, exponential wait 2, 4, 8 s (decision record 24-5)
# Same public chart API on two hosts (decision record 30): the first fetch uses query1; when the
# expected session's bar is missing, refetches wait 30, 60, 120 s and use query2.
HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
REFETCH_WAITS = (30, 60, 120)


class LiveDataError(RuntimeError):
    pass


def http_get(url: str, timeout: float = 30.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (fixed https host)
        return r.read()


def get_with_retry(url: str, get=http_get, sleep=time.sleep) -> bytes:
    """``get`` with up to RETRIES retries on HTTP 429 / 5xx (exponential wait). Same request,
    same honest User-Agent each time; any other error is raised at once."""
    for attempt in range(RETRIES + 1):
        try:
            return get(url)
        except urllib.error.HTTPError as e:
            if attempt == RETRIES or not (e.code == 429 or 500 <= e.code < 600):
                raise
            sleep(2 ** (attempt + 1))
    raise AssertionError("unreachable")


def chart_url(symbol: str, start: dt.date, end: dt.date, host: str = HOSTS[0]) -> str:
    p1 = int(dt.datetime.combine(start, dt.time(), dt.UTC).timestamp())
    p2 = int(dt.datetime.combine(end + dt.timedelta(days=1), dt.time(), dt.UTC).timestamp())
    q = urllib.parse.urlencode(
        {
            "period1": p1,
            "period2": p2,
            "interval": "1d",
            "includeAdjustedClose": "true",
            "events": "div|split",  # record 30 addendum 2: close_from_meta checks the date
        }
    )
    if host not in HOSTS:
        raise ValueError(f"unknown chart host {host}")
    return f"https://{host}/v8/finance/chart/{urllib.parse.quote(symbol)}?{q}"


def chart_meta(payload: bytes) -> dict:
    """What the response says about its freshness: meta.regularMarketTime and the last timestamp
    (UTC ISO), and the number of rows (decision record 30). Values only."""
    res = json.loads(payload)["chart"]["result"][0]
    ts = res.get("timestamp") or []

    def iso(t):
        return None if t is None else dt.datetime.fromtimestamp(t, dt.UTC).isoformat()

    return {
        "regular_market_time": iso(res.get("meta", {}).get("regularMarketTime")),
        "last_timestamp": iso(ts[-1]) if ts else None,
        "response_rows": len(ts),
    }


def parse_chart(payload: bytes) -> pd.DataFrame:
    doc = json.loads(payload)
    err = doc.get("chart", {}).get("error")
    if err:
        raise LiveDataError(f"chart error: {err}")
    res = doc["chart"]["result"][0]
    tz = ZoneInfo(res["meta"].get("exchangeTimezoneName", "America/New_York"))
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    dates = [dt.datetime.fromtimestamp(t, dt.UTC).astimezone(tz).date() for t in ts]
    df = pd.DataFrame(
        {k: q.get(k) for k in ("open", "high", "low", "close", "volume")},
        index=pd.DatetimeIndex(pd.to_datetime(dates), name="date"),
    ).astype(float)
    df["close_raw"] = df["close"]
    factor = (pd.Series(adj, index=df.index, dtype=float) / df["close"]) if adj else 1.0
    for c in ("open", "high", "low", "close"):
        df[c] = df[c] * factor
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df.dropna(subset=["open", "high", "low", "close"])


def last_final_session(now_utc: dt.datetime) -> dt.date:
    """The latest NYSE session whose bar is final at ``now_utc`` (16:00 ET close + 15 min)."""
    now = now_utc.astimezone(ET)
    day = now.date()
    if cal.is_session(day) and now.time() >= dt.time(16, SETTLE_MINUTES):
        return day
    return cal.last_session_on_or_before(day - dt.timedelta(days=1))


def past_gaps(df: pd.DataFrame, last: dt.date) -> list[dt.date]:
    """Sessions before ``last``, within the last GAP_SESSIONS, that have no row in ``df``."""
    window = cal.sessions(last - dt.timedelta(days=130), last)[-GAP_SESSIONS:-1]
    have = set(df.index.normalize())
    return [d.date() for d in window if d not in have and d >= df.index[0]]


def fetch(
    root: Path, now_utc: dt.datetime, get=http_get, sleep=time.sleep, host: str = HOSTS[0]
) -> dict:
    """Fetch every symbol, keep bars up to the last final session, write CSV + manifest (with
    each response's freshness: ``chart_meta``)."""
    last = last_final_session(now_utc)
    window = cal.sessions(last - dt.timedelta(days=int(HISTORY_SESSIONS * 1.6)), last)
    start = window[-HISTORY_SESSIONS].date()  # exactly HISTORY_SESSIONS sessions up to ``last``
    d = Path(root) / LIVE_DIR
    d.mkdir(parents=True, exist_ok=True)
    entries = {}
    for key, sym in SYMBOLS.items():
        payload = get_with_retry(chart_url(sym, start, last, host), get, sleep)
        df = parse_chart(payload)
        meta = chart_meta(payload)
        df = df.loc[df.index <= pd.Timestamp(last)]
        if df.empty:
            raise LiveDataError(f"{sym}: no bars")
        nulls = FL.null_rows(payload)
        null_expected = next((r for r in nulls if r["date"] == str(last)), None)
        filled = None
        if null_expected and pd.Timestamp(last) not in df.index:  # record 30 addition
            row, filled = FL.fill(
                sym, last, df.iloc[-1], host, get_with_retry, get, sleep, payload=payload
            )
            if row is not None:
                add = pd.DataFrame([row], index=pd.DatetimeIndex([pd.Timestamp(last)], name="date"))
                df = pd.concat([df, add[df.columns]]).sort_index()
        df, gap_fills = FL.fill_past(sym, df, past_gaps(df, last), host, get_with_retry, get, sleep)
        path = d / f"{key}.csv"
        data = df.to_csv(float_format="%.6f", date_format="%Y-%m-%d").encode()
        path.write_bytes(data)
        entries[f"{key}.csv"] = {
            "symbol": sym,
            "source": SOURCE,
            "retrieved_utc": now_utc.astimezone(dt.UTC).isoformat(timespec="seconds"),
            "timezone": "America/New_York (dates)",
            "adjustment": ADJUSTMENT,
            "sha256": hashlib.sha256(data).hexdigest(),
            "rows": len(df),
            "first": str(df.index[0].date()),
            "last": str(df.index[-1].date()),
            "host": host,
            **meta,
            "null_rows": nulls[-3:],
            "null_expected": null_expected,
            "filled": filled,
            "gap_fills": gap_fills,
            "gaps": [str(g) for g in past_gaps(df, last)],
        }
    manifest = {"role": "live", "last_final_session": str(last), "files": entries}
    (Path(root) / MANIFEST).write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


def load(root: Path) -> tuple[dict[str, pd.DataFrame], dict]:
    """Live frames (marked live) after checking every file against the manifest."""
    m = json.loads((Path(root) / MANIFEST).read_text(encoding="utf-8"))
    out = {}
    for name, e in m["files"].items():
        raw = (Path(root) / LIVE_DIR / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != e["sha256"]:
            raise LiveDataError(f"{name} does not match data/live/manifest.json")
        df = pd.read_csv(Path(root) / LIVE_DIR / name, index_col=0, parse_dates=True)
        df.index.name = "date"
        out[name.removesuffix(".csv")] = guard.mark_live(df)
    return out, m


def ticker_status(manifest: dict, expected: dt.date) -> dict[str, dict]:
    """Per symbol: last bar date, the expected session's row state (complete / filled / null /
    missing, with the empty columns), and the response's freshness fields (record 30)."""
    out = {}
    for e in manifest["files"].values():
        filled = e.get("filled") or {}
        source = filled.get("source")
        has = e["last"] >= str(expected)
        null = e.get("null_expected")
        state = ("filled" if source else "complete") if has else ("null" if null else "missing")
        out[e["symbol"]] = {
            "last": e["last"],
            "has_expected": has,
            "gaps": e.get("gaps", []),
            "row_state": state,
            "null_columns": (null or {}).get("null_columns"),
            "filled_source": source,
            "fill_tried": filled.get("tried"),
            "rows": e["rows"],
            "regular_market_time": e.get("regular_market_time"),
            "last_timestamp": e.get("last_timestamp"),
            "host": e.get("host"),
        }
    return out


STATE_KO = {
    "complete": "있음",
    "filled": "보완함",
    "null": "행 있음·값 비어 있음",
    "missing": "행 없음",
}


def describe(status: dict[str, dict]) -> str:
    """One log line: per symbol, the last date and the expected row's state."""
    parts = []
    for sym, st in status.items():
        mark = STATE_KO[st["row_state"]]
        if st["row_state"] == "filled":
            mark += f" {st['filled_source']}"
        if st["row_state"] == "null":
            mark += f" {','.join(st['null_columns'] or [])}"
            refused = [t.get("refused") for t in (st.get("fill_tried") or []) if t.get("refused")]
            if refused:
                mark += f", 보완 거부: {refused[-1]}"
        if st.get("gaps"):
            mark += f", 지난 거래일 누락 {','.join(st['gaps'])}"
        parts.append(
            f"{sym} 마지막 {st['last']} ({mark}, 행 {st['rows']}, "
            f"regularMarketTime {st['regular_market_time']})"
        )
    return " · ".join(parts)


def data_sha256(manifest: dict) -> str:
    files = {k: v["sha256"] for k, v in sorted(manifest["files"].items())}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def overlap_check(soxl: pd.DataFrame, reference: dict) -> dict:
    """Compare the live as-traded close with the development store's on the reference dates."""
    ref = pd.Series(reference["close_raw"], dtype=float)
    ref.index = pd.to_datetime(ref.index)
    common = ref.index.intersection(soxl.index)
    if len(common) == 0:
        return {"ok": True, "compared": 0, "note": "no overlapping dates"}
    rel = (soxl.loc[common, "close_raw"] / ref.loc[common] - 1).abs()
    bad = rel[rel > OVERLAP_TOLERANCE]
    return {
        "ok": bad.empty,
        "compared": int(len(common)),
        "max_rel_diff": float(rel.max()),
        "tolerance": OVERLAP_TOLERANCE,
        "outside": {str(k.date()): float(v) for k, v in bad.items()},
    }


def export_reference(root: Path, sessions_back: int = 60) -> Path:
    """One-time: the development store's as-traded SOXL closes of its last sessions (to
    2026-11-03), for the overlap check where the store itself is absent (GitHub Actions)."""
    from soxl_alert.data import store

    d = store.load_store_market(Path(root), "SOXL", since=pd.Timestamp("2026-01-01"))
    tail = d.frame["close_raw"].iloc[-sessions_back:]
    out = {
        "source": "data/raw/soxl_alert_store (development store), manifest sha256 " + d.meta.sha256,
        "column": "close_raw (as-traded)",
        "close_raw": {str(k.date()): float(v) for k, v in tail.items()},
    }
    path = Path(root) / REFERENCE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return path
