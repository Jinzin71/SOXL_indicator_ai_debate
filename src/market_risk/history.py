"""Judgment history: one level per Korean report date, plus a one-line note per day."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

SEED = Path(__file__).resolve().parents[2] / "config" / "market_risk" / "seed_history.json"


def load(path: Path) -> dict:
    """The state file, or the seed (the user's earlier report image) on the first run."""
    src = path if path.exists() else SEED
    data = json.loads(src.read_text(encoding="utf-8"))
    return {
        "days": dict(data.get("days", {})),
        "notes": dict(data.get("notes", {})),
        "gamma": dict(data.get("gamma", {})),
    }


def record(hist: dict, day: dt.date, level: str, note: str) -> dict:
    hist["days"][day.isoformat()] = level
    hist["notes"][day.isoformat()] = note
    return hist


def save(path: Path, hist: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    days = dict(sorted(hist["days"].items()))
    notes = dict(sorted(hist["notes"].items()))
    gam = dict(sorted(hist.get("gamma", {}).items()))
    path.write_text(
        json.dumps({"days": days, "notes": notes, "gamma": gam}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )


def segments(hist: dict) -> list[dict]:
    """Runs of consecutive equal levels: start, end, level, note of the run's first day."""
    out: list[dict] = []
    for d, lv in sorted(hist["days"].items()):
        if out and out[-1]["level"] == lv:
            out[-1]["end"] = d
        else:
            out.append({"start": d, "end": d, "level": lv, "note": hist["notes"].get(d, "")})
    return out


def counts(hist: dict) -> dict[str, int]:
    c = {k: 0 for k in ("완화", "주의", "경계", "위험", "보류")}
    for lv in hist["days"].values():
        c[lv] = c.get(lv, 0) + 1
    return c
