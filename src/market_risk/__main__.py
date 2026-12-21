"""CLI: python -m market_risk {collect,render,send,message}.

Daily flow: collect -> (Claude writes narrative.json) -> render -> send.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from market_risk import collect, render, telegram
from market_risk import history as hist_mod

NARRATIVE_KEYS = (
    "headline",
    "subline",
    "credit_note",
    "news_1",
    "news_2",
    "scenario_title",
    "scenario_line1",
    "scenario_line2",
    "news_sources",
    "history_note",
    "day_note",
)
# Printed after `collect` (and with a missing-key error) so the scheduled run writes a
# news-driven narrative even though its stored prompt predates these keys.
NARRATIVE_GUIDE = """
=== narrative.json guide (news-driven; all text Korean, casual tone) ===
Search AP and Reuters (and other major outlets if needed) for what moved US markets in the last
session and what is scheduled in the next 1-3 days. Use only facts you found; no invented numbers.
- headline: the day's risk picture tied to its news driver (e.g. "신용시장도 반등에 동참").
- subline: one concrete fact from snapshot numbers that backs the headline.
- news_1, news_2 (required), news_3 (optional): what moved the market overnight, one line each,
  concrete (who said what / which data / which stocks or sectors, with numbers from the article),
  ending with the outlet in parentheses, e.g. "... (Reuters)". About 55 Korean characters max.
- scenario_title: "<date> <specific scheduled event>에서 <specific outcome>이 나온다면".
- scenario_line1: which sectors / named stocks (Korean and US) benefit or suffer and why.
- scenario_line2: event time in KST, and what would weaken the scenario.
- credit_note, history_note, day_note, news_sources: as before.
"""


def _json(p) -> dict:
    return json.loads(Path(p).read_text(encoding="utf-8"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="market_risk")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", required=True)
    c.add_argument("--chain", help="SPX option chain JSON from a connector (see gamma.py)")
    r = sub.add_parser("render")
    r.add_argument("--snapshot", required=True)
    r.add_argument("--narrative", required=True)
    r.add_argument("--history", required=True)
    r.add_argument("--out", required=True)
    s = sub.add_parser("send")
    s.add_argument("--out", required=True)
    s.add_argument("--caption", default="")
    gp = sub.add_parser("gamma")
    gp.add_argument("--chain", help="SPX option chain JSON from a connector (see gamma.py)")
    cs = sub.add_parser("gamma-clearstreet")
    cs.add_argument("--files", nargs="+", required=True, help="globs of saved snapshot responses")
    cs.add_argument("--snapshot", required=True, help="snapshot.json from collect (updated)")
    cs.add_argument("--spot", type=float, help="SPX level (default: snapshot S&P 500 close)")
    sub.add_parser("should-send")
    m = sub.add_parser("message")
    m.add_argument("text")
    a = ap.parse_args(argv)

    if a.cmd == "collect":
        snap = collect.build(chain_file=a.chain)
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        print(
            json.dumps(
                {
                    "session": snap["session"],
                    "oas_date": snap["oas_date"],
                    "judgment": snap["judgment"],
                    "metrics": snap["metrics"],
                    "vol_stats": snap["vol_stats"],
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        print(NARRATIVE_GUIDE)
    elif a.cmd == "render":
        snap, narr = _json(a.snapshot), _json(a.narrative)
        missing = [k for k in NARRATIVE_KEYS if k not in narr]
        if missing:
            print(f"narrative missing keys: {missing}", file=sys.stderr)
            print(NARRATIVE_GUIDE, file=sys.stderr)
            return 2
        level = narr.get("level") or snap["judgment"]["level"]
        snap["judgment"]["level"] = level
        hist_path = Path(a.history)
        hist = hist_mod.load(hist_path)
        hist_mod.record(hist, dt.date.fromisoformat(snap["report_date"]), level, narr["day_note"])
        g = snap.get("gamma") or {}
        if g.get("flip"):
            hist.setdefault("gamma", {})[snap["session"]] = g["flip"]
        # S&P 500 closes of the panel's sessions with the flip recorded for each (None if none)
        snap["gamma_series"] = [(d, p, hist.get("gamma", {}).get(d)) for d, p, _ in snap["spx_ma"]]
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        render.daily(snap, narr, out / "daily.png")
        render.history(hist, snap["report_date"], out / "history.png", narr["history_note"])
        hist_mod.save(hist_path, hist)
        print(f"rendered {out / 'daily.png'} {out / 'history.png'}; level {level}")
    elif a.cmd == "send":
        out = Path(a.out)
        telegram.send_photo(out / "daily.png", a.caption)
        telegram.send_photo(out / "history.png")
        print("sent")
    elif a.cmd == "gamma":
        from market_risk import fetch, gamma

        if a.chain:
            chain = gamma.load_chain_file(Path(a.chain).read_bytes())
        else:
            chain = gamma.parse_chain(fetch.http_get(gamma.CHAIN, timeout=120))
        today = dt.datetime.now(collect.KST).date()
        f = gamma.flip(chain, today)
        print(
            json.dumps(
                {
                    "spot": chain["spot"],
                    "asof": chain["asof"],
                    "flip": f,
                    "contracts": len(chain["options"]),
                },
                ensure_ascii=False,
            )
        )
    elif a.cmd == "gamma-clearstreet":
        from market_risk import clearstreet, gamma

        snap = _json(a.snapshot)
        spot = a.spot or snap["quotes"]["spx"]["last"]
        today = dt.date.fromisoformat(snap["report_date"])
        rows = clearstreet.read_contracts(a.files)
        chain_d = clearstreet.build_chain(rows, spot, today, asof=f"Clear Street {today}")
        chain = gamma.load_chain_file(json.dumps(chain_d).encode())
        f = gamma.flip(chain, today)
        clearstreet.apply_flip(snap, f, spot, a.spot is not None, chain["asof"])
        Path(a.snapshot).write_text(json.dumps(snap, ensure_ascii=False, indent=1), "utf-8")
        expiries = sorted({o["expiry"] for o in chain_d["options"]})
        print(
            json.dumps(
                {
                    "flip": snap["gamma"].get("flip"),
                    "error": snap["gamma"].get("error"),
                    "session": snap["session"],
                    "spot": spot,
                    "contracts_read": len(rows),
                    "contracts_used": len(chain["options"]),
                    "dropped_strikes": chain_d["dropped_strikes"],
                    "expiries": expiries,
                },
                ensure_ascii=False,
            )
        )
    elif a.cmd == "should-send":
        from market_risk import uscal

        d = uscal.us_session_for_report(dt.datetime.now(dt.UTC))
        if uscal.is_trading_day(d):
            print(f"SEND: US session {d} was a trading day")
            return 0
        print(f"SKIP: US {d} was not a trading day (weekend or NYSE holiday); send nothing")
        return 3
    elif a.cmd == "message":
        telegram.send_message(a.text)
        print("sent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
