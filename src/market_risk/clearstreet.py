"""SPX option chain from Clear Street connector responses -> chain file -> gamma flip.

The scheduled run calls the Clear Street connector's get_market_data_snapshot
(underlying_instrument_id=SPX, expiry=YYYY-MM-DD) once per expiry. Large responses are saved by
the session as one-line JSON files ({"data": [...], "metadata": ...}); smaller ones the run saves
itself. Each contract carries ``symbol`` ("SPXW  261221P02800000"), ``open_interest`` and
``greeks`` (``iv``, ``gamma``, ``theo_price`` as strings).

IV: the connector's ``iv`` when it is positive; otherwise (weekends: all "0") it is backed out
of ``theo_price`` with Black-Scholes on the out-of-the-money leg of each strike (rate 4%,
dividend yield 1.3%) and used for both legs. Method from the 2026-12-19 check (flip 7,313.15
with spot 7,301.33 over 17 expiries; the user's reference report showed 7,248.83).
"""

from __future__ import annotations

import datetime as dt
import glob
import json
import math
import re
from statistics import NormalDist

from market_risk import uscal

SYMBOL = re.compile(r"^SPXW?\s+(\d{6})([CP])(\d{8})$")
RATE, DIV = 0.04, 0.013
BAND = 0.15
MIN_CONTRACTS = 1000  # with open interest; a full read has several thousand
_N = NormalDist()


def _price(is_call: bool, fwd: float, k: float, t: float, v: float) -> float:
    d1 = (math.log(fwd / k) + 0.5 * v * v * t) / (v * math.sqrt(t))
    d2 = d1 - v * math.sqrt(t)
    if is_call:
        return fwd * _N.cdf(d1) - k * _N.cdf(d2)
    return k * _N.cdf(-d2) - fwd * _N.cdf(-d1)


def implied_vol(is_call: bool, spot: float, k: float, t: float, price: float) -> float | None:
    fwd = spot * math.exp((RATE - DIV) * t)
    p = price * math.exp(RATE * t)  # undiscounted
    intrinsic = max(0.0, (fwd - k) if is_call else (k - fwd))
    if p <= intrinsic + 1e-6:
        return None
    lo, hi = 1e-3, 3.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if _price(is_call, fwd, k, t, mid) > p:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def _num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def read_contracts(paths: list[str]) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    for pattern in paths:
        for f in glob.glob(pattern):
            try:
                with open(f, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            items = data.get("data", []) if isinstance(data, dict) else data
            for o in items if isinstance(items, list) else []:
                if isinstance(o, dict) and SYMBOL.match(str(o.get("symbol", ""))):
                    rows[o["symbol"]] = o
    return rows


def build_chain(rows: dict[str, dict], spot: float, today: dt.date, asof: str = "") -> dict:
    by_strike: dict[tuple, dict] = {}
    for sym, o in rows.items():
        m = SYMBOL.match(sym)
        exp = dt.datetime.strptime(m.group(1), "%y%m%d").date()
        k = int(m.group(3)) / 1000
        oi = _num(o.get("open_interest"))
        if exp < today or oi <= 0 or abs(k / spot - 1) > BAND:
            continue
        g = o.get("greeks") or {}
        t = max((exp - today).days, 0.5) / 365
        leg = {"iv": _num(g.get("iv")), "theo": _num(g.get("theo_price")), "oi": oi, "t": t}
        by_strike.setdefault((exp, k), {})[m.group(2)] = leg
    out, dropped = [], 0
    for (exp, k), legs in by_strike.items():
        vol = next((leg["iv"] for leg in legs.values() if leg["iv"] > 0), None)
        if vol is None:
            cp = "C" if k >= spot else "P"  # out-of-the-money leg
            leg = legs.get(cp)
            if leg and leg["theo"] > 0:
                vol = implied_vol(cp == "C", spot, k, leg["t"], leg["theo"])
        if vol is None or not 0.03 <= vol <= 1.5:
            dropped += 1
            continue
        for cp, leg in legs.items():
            out.append(
                {
                    "expiry": exp.isoformat(),
                    "type": cp,
                    "strike": k,
                    "open_interest": leg["oi"],
                    "iv": round(vol, 4),
                }
            )
    return {"spot": spot, "asof": asof, "options": out, "dropped_strikes": dropped}


def refresh_quote(snap: dict, key: str, last: float, latest: dt.date) -> None:
    """Move an index card (``spx``, ``nasdaq``) to the latest close when its own source is exactly
    one session behind (otherwise the daily change would span several sessions, so the card keeps
    its older date). The judgment's inputs are not touched."""
    q = snap.get("quotes", {}).get(key, {})
    if q.get("date") == uscal.last_session_for_report(latest).isoformat():
        snap["quotes"][key] = {
            "last": last,
            "chg_pct": (last / q["last"] - 1) * 100,
            "date": latest.isoformat(),
        }


def usable_flip(flip: float | None, used: int, hist: dict, session: str):
    """``(flip, recorded)``: the fresh flip, else the one already recorded for ``session``.

    The connector returns open interest 0 for almost every contract from some time in the Korean
    morning until the exchange publishes the new figures. A handful of left-over contracts would
    still give a number, so a thin chain counts as no flip.
    """
    if flip is not None and used >= MIN_CONTRACTS:
        return flip, False
    old = hist.get("gamma", {}).get(session)
    return old, old is not None


def apply_flip(snap: dict, flip: float | None, spot: float, live_spot: bool, asof: str) -> dict:
    """Write the flip into the snapshot, under the session the option chain belongs to.

    On a Korean morning FRED and Cboe still end one session back while the chain is from the
    latest close. With a live SPX level the snapshot's session moves to that close (the older
    cards then show their own dates). Without one the flip would be paired with, and recorded
    for, the previous session, so it is dropped and the 50-day panel is used.
    """
    latest = uscal.last_session_for_report(dt.date.fromisoformat(snap["report_date"]))
    if live_spot:
        refresh_quote(snap, "spx", spot, latest)
    stale = dt.date.fromisoformat(snap["session"]) < latest
    if flip is None:
        snap["gamma"] = {"error": "no flip found"}
    elif stale and not live_spot:
        snap["gamma"] = {"error": f"no SPX level for the {latest} session"}
    else:
        if stale:
            snap["session"] = latest.isoformat()
        snap["gamma"] = {
            "flip": round(flip, 2),
            "spot": spot,
            "asof": asof,
            "source": "Clear Street",
        }
    return snap
