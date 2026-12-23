"""The newest full SOXL research report: background for the integrated reading.

The weekly research run saves its report on the ``report-state`` branch; older ones are in
``research/soxl_reports`` and in the ECC repository, which is only read. The newest of all wins,
and its date always travels with the text.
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
WEEKLY_REF = "refs/remotes/origin/report-state"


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
    fmt = "--format=%(refname)"
    own = ["HEAD", *_git(own_dir, "for-each-ref", fmt, WEEKLY_REF).decode().split()]
    places = [("own", own_dir, own)]
    if ecc_dir and Path(ecc_dir).is_dir():
        refs = _git(ecc_dir, "for-each-ref", fmt, "refs/remotes/origin").decode().split()
        places.append(("ECC", ecc_dir, [r for r in refs if not r.endswith("/HEAD")]))
    rows = [
        (*found, source, repo)
        for source, repo, refs in places
        for found in _found(repo, refs)
        if found[0] <= day.isoformat()
    ]
    if rows:
        date, memo, ref, path, source, repo = max(rows, key=lambda r: r[:2])
        data = _git(repo, "show", f"{ref}:{path}")
        return {
            "date": date,
            "path": path,
            "source": source,
            "text": data.decode("utf-8") if memo else pdf_text(data),
            "old": (day - dt.date.fromisoformat(date)).days > OLD_DAYS,
        }
    raise RuntimeError(f"no SOXL research report up to {day}")
