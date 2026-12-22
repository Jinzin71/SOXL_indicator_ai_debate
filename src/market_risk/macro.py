"""Official macro facts for the integrated card (moved from Jinzin71/SOXL_agentnews).

Treasury's own daily CSV has the same evening's yields, a day before FRED. The monthly numbers
come from FRED. Every fact is optional: a failed source is listed in ``errors``.
"""

from __future__ import annotations

import csv
import datetime as dt
import io

from market_risk import fetch

TREASURY = (
    "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
    "daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve"
    "&field_tdr_date_value={year}&page&_format=csv"
)
MONTHLY = {  # key: (FRED series, Korean name, year-over-year too)
    "cpi": ("CPIAUCSL", "CPI", True),
    "core_cpi": ("CPILFESL", "근원 CPI", True),
    "ppi": ("PPIFIS", "PPI", True),
    "retail": ("RSAFS", "소매판매", False),
}


def parse_treasury(payload: bytes) -> list[dict]:
    out = []
    for r in csv.DictReader(io.StringIO(payload.decode("utf-8-sig"))):
        try:
            day = dt.datetime.strptime(r["Date"], "%m/%d/%Y").date()
            out.append({"date": day, "y2": float(r["2 Yr"]), "y10": float(r["10 Yr"])})
        except (KeyError, ValueError):
            continue
    return sorted(out, key=lambda x: x["date"])


def treasury(today: dt.date, get=fetch.http_get) -> dict:
    rows: list[dict] = []
    for year in (today.year, today.year - 1):
        try:
            rows = parse_treasury(fetch._retry(TREASURY.format(year=year), get, (5,))) + rows
        except RuntimeError:
            if year != today.year:
                raise
        if len(rows) >= 2:
            break
    prev, last = rows[-2], rows[-1]
    return {
        "date": last["date"].isoformat(),
        "y2": last["y2"],
        "y2_chg_bp": round((last["y2"] - prev["y2"]) * 100),
        "y10": last["y10"],
        "y10_chg_bp": round((last["y10"] - prev["y10"]) * 100),
        "spread_bp": round((last["y10"] - last["y2"]) * 100),
    }


def monthly(sid: str, today: dt.date, yoy: bool, get=fetch.http_get) -> dict:
    s = fetch.fred_series(sid, today - dt.timedelta(days=500), get)
    (day, v), (_, prev) = s[-1], s[-2]
    out = {"month": f"{day:%Y-%m}", "mom_pct": round((v / prev - 1) * 100, 2)}
    if yoy:  # the same month a year earlier, by date (a missing month must not shift it)
        base = dict(s).get(day.replace(year=day.year - 1))
        out["yoy_pct"] = None if base is None else round((v / base - 1) * 100, 1)
    return out


def collect(today: dt.date, get=fetch.http_get) -> dict:
    out: dict = {"errors": []}

    def take(key, f):
        try:
            out[key] = f()
        except Exception as e:  # noqa: BLE001 (optional facts)
            out["errors"].append(f"{key}: {type(e).__name__}")

    take("treasury", lambda: treasury(today, get))

    def fed():
        start = today - dt.timedelta(days=30)
        lo, hi = (fetch.fred_series(s, start, get)[-1] for s in ("DFEDTARL", "DFEDTARU"))
        return {"date": hi[0].isoformat(), "low": lo[1], "high": hi[1]}

    take("fed_target", fed)
    for key, (sid, _, yoy) in MONTHLY.items():
        take(key, lambda sid=sid, yoy=yoy: monthly(sid, today, yoy, get))
    return out


def line(m: dict) -> str:
    """One line for the card from whatever was collected."""
    out = []
    t = m.get("treasury")
    if t:
        out.append(f"2년물 {t['y2']:.2f}% · 10년물 {t['y10']:.2f}%")
    f = m.get("fed_target")
    if f:
        out.append(f"기준금리 {f['low']:.2f}~{f['high']:.2f}%")
    for key in ("cpi", "core_cpi"):
        c = m.get(key)
        if c and c.get("yoy_pct") is not None:
            out.append(f"{MONTHLY[key][1]} {c['yoy_pct']:.1f}%({int(c['month'][5:])}월)")
    return "   ·   ".join(out)
