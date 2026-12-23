"""The living list of open SOXL questions, renewed on every report day.

The list is ``market_risk/issues.json`` on the ``report-state`` branch. Claude writes the renewed
list; ``renew`` refuses one that skipped a search area, silently dropped an open question, or
left out the same-day deep look on a day that needs it.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from market_risk import heat

SEED = Path(__file__).resolve().parents[2] / "config" / "market_risk" / "seed_issues.json"
BEATS = {
    "regulation": "반도체 규제: 수출통제, 관세, 보조금",
    "companies": "주요 반도체 기업: 실적, 가이던스, 조사·소송, 큰 계약",
    "ai_spending": "AI 투자: 대형 고객의 투자 계획과 자금 조달",
    "supply": "메모리·파운드리: 가격, 증설, 공급 차질",
    "rates": "금리: 연준, 물가, 고용, 장기 금리",
    "geopolitics": "지정학: 대만, 중동, 유가",
    "flows": "수급: SOXL 상품 변경, 지수 편입·제외, 옵션 만기",
    "open": "위 분야 밖에서 반도체주를 움직인 것",
}
MAX_OPEN = 10
KEEP_CLOSED_DAYS = 60
SHARP_DAY_PCT = 10  # used only when the past year's comparison is missing
TEXT_FIELDS = ("id", "title", "beat", "importance", "status", "latest", "latest_date", "source")


def load(path: Path) -> dict:
    """The saved list, or the seed on the first run."""
    src = path if path.exists() else SEED
    return json.loads(src.read_text(encoding="utf-8"))


def sharp_day(snap: dict) -> str | None:
    """Why the session's SOXL move asks for a deep look, or None."""
    s = snap.get("soxl")
    if not s or s.get("stale"):  # an older session's move was handled on its own day
        return None
    h = s.get("heat")
    if h and h["day_rarer_pct"] is not None:
        return f"SOXL {h['day_pct']:+.2f}% in one day" if heat.day_sharp(h) else None
    move = (s.get("technical") or {}).get("change_pct_1d")
    if move is not None and abs(move) >= SHARP_DAY_PCT:
        return f"SOXL {move:+.2f}% in one day"
    return None


def _date(value, day: dt.date, what: str) -> str:
    try:
        d = dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what}: not a YYYY-MM-DD date: {value!r}") from None
    if d > day:
        raise ValueError(f"{what}: {value} is after the report date {day}")
    return value


def _issue(x: dict, old: dict | None, day: dt.date) -> dict:
    name = x.get("id") or x.get("title") or "?"
    missing = [k for k in TEXT_FIELDS if not str(x.get(k) or "").strip()]
    if missing:
        raise ValueError(f"issue {name}: missing {missing}")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", x["id"]):
        raise ValueError(f"issue {name}: id must be lowercase words joined by hyphens")
    for key, allowed in (
        ("beat", tuple(BEATS)),
        ("importance", ("high", "normal")),
        ("status", ("open", "closed")),
    ):
        if x[key] not in allowed:
            raise ValueError(f"issue {name}: {key} must be one of {allowed}")
    _date(x["latest_date"], day, f"issue {name}: latest_date")
    if old and x["latest_date"] < old["latest_date"]:
        raise ValueError(f"issue {name}: latest_date is older than the saved {old['latest_date']}")
    out = {k: x[k] for k in TEXT_FIELDS}
    out["next"] = x.get("next") or ""
    out["opened"] = old["opened"] if old else day.isoformat()
    if x["status"] == "closed":
        if not x.get("closed_reason"):
            raise ValueError(f"issue {name}: closing it needs a closed_reason")
        out["closed_reason"] = x["closed_reason"]
        was_closed = old and old["status"] == "closed"
        out["closed"] = old["closed"] if was_closed else day.isoformat()
    return out


def deep_reasons(snap: dict | None, issues: list[dict], day: dt.date) -> list[str]:
    """Why the day needs a deep look: a sharp SOXL day, or an important question opened today."""
    move = sharp_day(snap) if snap else None
    new = [
        f"new important issue: {x['title']}"
        for x in issues
        if x["status"] == "open" and x["importance"] == "high" and x["opened"] == day.isoformat()
    ]
    return ([move] if move else []) + new


def _deep(deep: dict | None, reasons: list[str], root: Path) -> dict | None:
    if not deep:
        if reasons:
            raise ValueError(f"a deep look is needed today ({'; '.join(reasons)}): add 'deep'")
        return None
    if deep.get("skipped"):
        return {"skipped": deep["skipped"]}
    if not deep.get("topic") or not deep.get("file"):
        raise ValueError("deep needs 'topic' and 'file', or 'skipped' with the reason")
    if not (root / deep["file"]).is_file():
        raise ValueError(f"deep look file not found: {root / deep['file']}")
    return {"topic": deep["topic"], "file": deep["file"]}


def renew(saved: dict, new: dict, day: dt.date, root: Path, snap: dict | None = None) -> dict:
    """The list to save for ``day``; ValueError says what the renewal left out.

    ``root`` is the checkout that holds the deep look files. Without ``snap`` (the weekly
    research) no deep look is asked for.
    """
    if saved["date"] > day.isoformat():
        raise ValueError(f"the saved list is newer ({saved['date']}) than {day}")
    searched = new.get("searched") or {}
    skipped = [k for k in BEATS if not str(searched.get(k) or "").strip()]
    if skipped:
        raise ValueError(f"search areas without a result line in 'searched': {skipped}")
    before = {x["id"]: x for x in saved["issues"]}
    issues = [_issue(x, before.get(x.get("id")), day) for x in new.get("issues") or []]
    ids = [x["id"] for x in issues]
    if len(set(ids)) != len(ids):
        raise ValueError("the same issue id appears twice")
    lost = [i for i, x in before.items() if x["status"] == "open" and i not in ids]
    if lost:
        raise ValueError(f"open issues missing from the renewal (keep or close them): {lost}")
    is_open = [x for x in issues if x["status"] == "open"]
    if not 1 <= len(is_open) <= MAX_OPEN:
        raise ValueError(f"{len(is_open)} open issues; keep 1 to {MAX_OPEN} (merge or close)")
    deep = _deep(new.get("deep"), deep_reasons(snap, issues, day) if snap else [], root)
    limit = (day - dt.timedelta(days=KEEP_CLOSED_DAYS)).isoformat()
    closed = [x for x in issues if x["status"] == "closed"]
    closed += [x for i, x in before.items() if i not in ids]  # closed on an earlier day
    closed = [x for x in closed if x["closed"] >= limit]
    return {
        "date": day.isoformat(),
        "searched": {k: searched[k] for k in BEATS},
        "deep": deep,
        "issues": is_open + closed,
    }


def save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def summary(data: dict) -> str:
    """The open questions as text for the run that renews them."""
    lines = [f"Open SOXL issues, renewed {data['date']}:"]
    for x in data["issues"]:
        if x["status"] == "open":
            lines.append(
                f"- [{x['id']}] ({x['beat']}, {x['importance']}, since {x['opened']}) "
                f"{x['title']}: {x['latest']} ({x['latest_date']}). Next: {x['next'] or '-'}"
            )
    return "\n".join(lines)
