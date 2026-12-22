"""The newest SOXL research report of the ECC repository: background for the integrated reading.

ECC is only read. Its reports are dated and appear irregularly, so the date always travels with
the text. The copy in ``research/soxl_reports`` is used when no ECC checkout is available.
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
from pathlib import Path

REPORT = re.compile(
    r"^(?:reports|research/soxl_reports)/(\d{4}-\d{2}-\d{2})/"
    r"(soxl-decision-memo\.md|soxl-report-[\d-]+\.pdf)$"
)
OLD_DAYS = 14


def _git(repo, *args) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def _pdf_text(data: bytes) -> str:
    cmd = ["pdftotext", "-layout", "-", "-"]
    return subprocess.run(cmd, input=data, check=True, capture_output=True).stdout.decode("utf-8")


def _found(repo, refs) -> list[tuple[str, bool, str, str]]:
    """(date, is memo, ref, path) of every report in ``refs``."""
    out = []
    for ref in refs:
        for path in _git(repo, "ls-tree", "-r", "--name-only", ref).decode("utf-8").splitlines():
            if m := REPORT.match(path):
                out.append((m[1], m[2].endswith(".md"), ref, path))
    return out


def load(day: dt.date, ecc_dir=None, own_dir=".", pdf_text=_pdf_text) -> dict:
    """``{"date", "path", "source", "text", "old"}`` of the newest report up to ``day``.

    Reports live on more than one ECC branch, so every remote branch is searched. On one date the
    decision memo (Markdown) wins over the PDF.
    """
    tries = []
    if ecc_dir and Path(ecc_dir).is_dir():
        fmt = "--format=%(refname)"
        refs = _git(ecc_dir, "for-each-ref", fmt, "refs/remotes/origin").decode().split()
        tries.append(("ECC", ecc_dir, [r for r in refs if not r.endswith("/HEAD")]))
    tries.append(("copy", own_dir, ["HEAD"]))
    for source, repo, refs in tries:
        rows = [r for r in _found(repo, refs) if r[0] <= day.isoformat()]
        if not rows:
            continue
        date, memo, ref, path = max(rows)
        data = _git(repo, "show", f"{ref}:{path}")
        return {
            "date": date,
            "path": path,
            "source": source,
            "text": data.decode("utf-8") if memo else pdf_text(data),
            "old": (day - dt.date.fromisoformat(date)).days > OLD_DAYS,
        }
    raise RuntimeError(f"no SOXL research report up to {day}")
