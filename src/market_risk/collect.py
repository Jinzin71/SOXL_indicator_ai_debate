"""Build the day's snapshot (all numbers in the report) from live public data."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from market_risk import fetch, gamma
from market_risk.judge import judge

KST = ZoneInfo("Asia/Seoul")
MONTH = dict(zip("FGHJKMNQUVXZ", range(1, 13), strict=True))
VX_SESSIONS = 10


def vx_label(symbol: str, today: dt.date) -> tuple[str, str]:
    m = fetch.MONTHLY_VX.match(symbol)
    month = MONTH[m.group(1)]
    year = (today.year // 10) * 10 + int(m.group(2))
    if year < today.year:
        year += 10
    return f"{year % 100}년 {month}월물", f"{month}월물"


def vol_stats(rows: list[tuple[str, float, float]]) -> dict:
    """rows: (date, spot, vx2) oldest first, over the last sessions."""
    inv = [s > f for _, s, f in rows]
    inversion_days = 0
    for x in reversed(inv):
        if not x:
            break
        inversion_days += 1
    since_end = 0
    if not inv[-1] and any(inv):
        for x in reversed(inv):
            if x:
                break
            since_end += 1
    if inversion_days:
        title = f"VIX 역전 {inversion_days}거래일째"
    elif since_end:
        title = f"VIX 역전 해소 {since_end}거래일째"
    else:
        title = "VIX 기간구조 정상"
    futs = [f for _, _, f in rows]
    streak = 0
    for a, b in zip(reversed(futs[:-1]), reversed(futs[1:]), strict=True):
        if b > a:
            streak += 1
        else:
            break
    return {
        "gap": rows[-1][1] - rows[-1][2],
        "inversion_days": inversion_days,
        "since_inversion_end": since_end,
        "title": title,
        "vx2_chg_pct": (futs[-1] / futs[-2] - 1) * 100 if len(futs) > 1 else 0.0,
        "vx2_up_streak": streak,
    }


def build(
    now_utc: dt.datetime | None = None, get=fetch.http_get, chain_file: str | None = None
) -> dict:
    now_utc = now_utc or dt.datetime.now(dt.UTC)
    report = now_utc.astimezone(KST).date()
    start = report - dt.timedelta(days=200)
    series, sources = {}, {}
    for k in fetch.QUOTES:
        if k == "wti":
            series[k], sources[k] = fetch.wti_series(start, now_utc, get=get)
        else:
            series[k], sources[k] = fetch.series(k, start, get=get)
    spx = series["spx"]
    # FRED posts the S&P 500 about a day after Nasdaq and VIX: the session is the latest close
    # among them, and a card whose own date is older says so.
    session = max(series["nasdaq"][-1][0], series["vix"][-1][0], spx[-1][0])

    def chg(k):
        s = series[k]
        return s[-1][1], s[-2][1]

    quotes = {}
    for k in ("nasdaq", "spx", "wti"):
        last, prev = chg(k)
        quotes[k] = {"last": last, "chg_pct": (last / prev - 1) * 100}
    last, prev = chg("ust10")
    quotes["ust10"] = {"last": last, "chg_bp": round((last - prev) * 100)}
    for k in quotes:
        quotes[k]["date"] = series[k][-1][0].isoformat()

    closes = [c for _, c in spx]
    ma = [sum(closes[i - 49 : i + 1]) / 50 for i in range(49, len(closes))]
    spx_ma = [(d.isoformat(), c, m) for (d, c), m in zip(spx[49:], ma, strict=True)][-5:]

    oas_all = fetch.fred_oas(session - dt.timedelta(days=30), get=get)
    oas = {k: [(d.isoformat(), v) for d, v in s[-6:]] for k, s in oas_all.items()}
    hy = oas_all["hy"]

    sessions = [d for d, _ in series["vix"] if d <= session][-VX_SESSIONS:]
    curves = {}
    for d in sessions:
        try:
            curves[d] = fetch.vx_curve(d, get=get)
        except RuntimeError:
            continue
    if not any(curves.values()):
        page = fetch.parse_vx_page(fetch._retry(fetch.CBOE_VX_PAGE, get))
        curves = {d: c for d, c in page.items() if d in sessions}
    latest = max(d for d, c in curves.items() if c)
    sym2 = fetch.second_month(curves[latest], latest)[0]
    vix_spot = dict(series["vix"])
    rows = []
    for d in sessions:
        price = next((p for s, _, p in curves.get(d, []) if s == sym2), None)
        if price is not None and d in vix_spot:
            rows.append((d.isoformat(), vix_spot[d], price))
    label, short = vx_label(sym2, report)

    gam = None
    try:
        if chain_file:
            with open(chain_file, "rb") as fh:
                chain = gamma.load_chain_file(fh.read())
        else:
            chain = gamma.parse_chain(fetch._retry(gamma.CHAIN, get, waits=(5, 15)))
        f = gamma.flip(chain, session)
        if f is not None:
            gam = {
                "flip": round(f, 2),
                "spot": chain["spot"],
                "asof": chain["asof"],
                "source": "커넥터" if chain_file else "Cboe",
            }
    except Exception as e:  # noqa: BLE001 (the report falls back to the 50-day panel)
        gam = {"error": f"{type(e).__name__}: {str(e)[:120]}"}

    metrics = {
        "hy_change_bp": round((hy[-1][1] - hy[-6][1]) * 100) if len(hy) >= 6 else None,
        "hy_level": hy[-1][1] if hy else None,
        "vix": rows[-1][1] if rows else None,
        "vx2": rows[-1][2] if rows else None,
        "spx": spx_ma[-1][1],
        "ma50": spx_ma[-1][2],
        "spx_chg_pct": quotes["spx"]["chg_pct"],
    }
    return {
        "report_date": report.isoformat(),
        "session": session.isoformat(),
        "oas_date": hy[-1][0].isoformat(),
        "quotes": quotes,
        "sources": sorted(set(sources.values())),
        "oas": oas,
        "vix": rows[-3:],
        "vx2_symbol": sym2,
        "vx2_label": label,
        "vx2_short": short,
        "vol_stats": vol_stats(rows),
        "spx_ma": spx_ma,
        "gamma": gam,
        "metrics": metrics,
        "judgment": judge(metrics),
    }
