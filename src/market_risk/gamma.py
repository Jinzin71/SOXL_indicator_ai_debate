"""S&P 500 gamma flip estimate from the public Cboe delayed SPX option chain.

Dealer gamma exposure (GEX) at a hypothetical index level S, under the usual convention that
dealers are long the calls and short the puts that customers hold:

    GEX(S) = sum over options of  sign * OI * 100 * gamma_BS(S, K, T, iv) * S^2 * 0.01
             sign = +1 for calls, -1 for puts

The gamma flip is the level where GEX(S) changes sign (scanned on a grid around spot, then
refined linearly). Inputs: open interest and implied volatility per contract; gamma is
recomputed with Black-Scholes at each S (no rates or dividends). This is an estimate: the
convention on dealer positioning is an assumption, and vendors use their own variations.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re

CHAIN = "https://cdn.cboe.com/api/global/delayed_quotes/options/_SPX.json"
SYMBOL = re.compile(r"^[A-Z]+W?(\d{6})([CP])(\d{8})$")
MAX_DAYS = 90
GRID = 0.15  # +-15% around spot
STEPS = 301


def parse_chain(payload: bytes) -> dict:
    """{'spot', 'asof', 'options': [(expiry, is_call, strike, oi, iv)]}."""
    data = json.loads(payload)
    d = data.get("data", data)
    spot = float(d.get("current_price") or d.get("close"))
    asof = data.get("timestamp") or d.get("last_trade_time") or ""
    out = []
    for o in d.get("options", []):
        m = SYMBOL.match(o.get("option", ""))
        if not m:
            continue
        oi = float(o.get("open_interest") or 0)
        iv = float(o.get("iv") or 0)
        if oi <= 0 or iv <= 0:
            continue
        exp = dt.datetime.strptime(m.group(1), "%y%m%d").date()
        out.append((exp, m.group(2) == "C", int(m.group(3)) / 1000, oi, iv))
    return {"spot": spot, "asof": str(asof), "options": out}


def bs_gamma(s: float, k: float, t: float, iv: float) -> float:
    if t <= 0 or iv <= 0 or s <= 0:
        return 0.0
    v = iv * math.sqrt(t)
    d1 = (math.log(s / k) + 0.5 * iv * iv * t) / v
    return math.exp(-0.5 * d1 * d1) / (math.sqrt(2 * math.pi) * s * v)


def gex(s: float, options, today: dt.date) -> float:
    total = 0.0
    for exp, is_call, k, oi, iv in options:
        # time to the 16:00 ET close of the expiry day, at least a quarter of a day
        t = max((exp - today).days + 0.25, 0.25) / 365
        g = bs_gamma(s, k, t, iv)
        total += (1 if is_call else -1) * oi * 100 * g * s * s * 0.01
    return total


def flip(chain: dict, today: dt.date) -> float | None:
    """The zero crossing of GEX nearest to spot, or None if GEX keeps one sign on the grid."""
    opts = [o for o in chain["options"] if 0 <= (o[0] - today).days <= MAX_DAYS]
    if not opts:
        return None
    spot = chain["spot"]
    grid = [spot * (1 - GRID + 2 * GRID * i / (STEPS - 1)) for i in range(STEPS)]
    vals = [gex(s, opts, today) for s in grid]
    best = None
    for i in range(len(grid) - 1):
        s0, v0, s1, v1 = grid[i], vals[i], grid[i + 1], vals[i + 1]
        if v0 == 0 or (v0 < 0) != (v1 < 0):
            x = s0 - v0 * (s1 - s0) / (v1 - v0) if v1 != v0 else s0
            if best is None or abs(x - spot) < abs(best - spot):
                best = x
    return best


def load_chain_file(payload: bytes) -> dict:
    """A chain prepared by the scheduled run from a connector (e.g. Clear Street):
    {"spot": 7301.3, "asof": "...", "options": [{"expiry": "2027-01-15", "type": "C",
    "strike": 7300, "open_interest": 1234, "iv": 0.15}, ...]}. iv as a fraction (0.15)."""
    d = json.loads(payload)
    out = []
    for o in d.get("options", []):
        oi, iv = float(o.get("open_interest") or 0), float(o.get("iv") or 0)
        if iv > 3:  # given in percent
            iv /= 100
        if oi <= 0 or iv <= 0:
            continue
        exp = dt.date.fromisoformat(str(o["expiry"])[:10])
        is_call = str(o["type"]).upper().startswith("C")
        out.append((exp, is_call, float(o["strike"]), oi, iv))
    return {"spot": float(d["spot"]), "asof": str(d.get("asof", "")), "options": out}
