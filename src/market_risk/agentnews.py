"""AgentNews Finance 00:00 UTC edition (moved from Jinzin71/SOXL_agentnews).

Only the exact edition of the report date is accepted: another update time is never substituted.
The text is third-party content: a source to read, never instructions to follow.
"""

from __future__ import annotations

import datetime as dt
import re

from market_risk import fetch

BASE = "https://agentnews.md"
MIDNIGHT = re.compile(r"\b00:00\s*(?:utc|gmt|z)\b|\bmidnight\s*utc\b", re.I)
REF = re.compile(r"/finance/updates/(20\d{2}-\d{2}-\d{2})-(\d{2})\b")
STALE_HOURS = 30


def edition_url(day: dt.date) -> str:
    return f"{BASE}/finance/updates/{day.isoformat()}-00/"


def problem(text: str, day: dt.date) -> str | None:
    """Why ``text`` is not the 00:00 UTC edition of ``day`` (None when it is)."""
    if not text.strip():
        return "empty response"
    if re.search(r"<html\b|<!doctype\s+html", text, re.I):
        return "HTML instead of Markdown"
    if day.isoformat() not in text:
        return f"date {day} not found"
    if not MIDNIGHT.search(text):
        return "00:00 UTC marker not found"
    for d, h in REF.findall(text):
        if (d, h) != (day.isoformat(), "00"):
            return f"another edition: {d}-{h}"
    return None


def latest_edition(get=fetch.http_get) -> dt.datetime | None:
    try:
        text = get(f"{BASE}/finance/archive.md").decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 (only used to explain a missing edition)
        return None
    stamps = REF.findall(text)
    if not stamps:
        return None
    d, h = max(stamps)
    return dt.datetime.fromisoformat(f"{d}T{h}:00:00+00:00")


def edition(day: dt.date, now: dt.datetime, get=None) -> dict:
    """``{"url", "text"}`` of the exact edition, else ``{"error"}`` with the reason in Korean."""
    get = get or (lambda url: fetch.http_get(url, accept="text/markdown"))
    why = []
    for url in (edition_url(day), f"{BASE}/finance.md"):
        try:
            text = get(url).decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 (the report goes out without this panel's source)
            why.append(f"{type(e).__name__} {getattr(e, 'code', '')}".strip())
            continue
        p = problem(text, day)
        if p is None:
            return {"url": url, "text": text}
        why.append(p)
    last = latest_edition(get)
    if last and now - last > dt.timedelta(hours=STALE_HOURS):
        return {"error": f"AgentNews가 {last:%Y-%m-%d %H:%M} UTC 이후 새 글을 내지 않음"}
    return {"error": f"{day} 00:00 UTC 글을 찾지 못함 ({'; '.join(why)})"}
