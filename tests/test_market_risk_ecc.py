import datetime as dt
import subprocess

import pytest

from market_risk import ecc


def git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


def make(repo, files, ref=None):
    repo.mkdir(exist_ok=True)
    git(repo, "init", "-q")
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "x")
    if ref:
        git(repo, "update-ref", f"refs/remotes/origin/{ref}", "HEAD")


def pdf(data):
    return "pdf:" + data.decode()


def test_newest_report_over_every_branch(tmp_path):
    e = tmp_path / "ecc"
    make(e, {"reports/2026-12-14/soxl-report-2026-12-14.pdf": "new", "README.md": "x"}, "main")
    memo = {
        "reports/2026-12-09/soxl-decision-memo.md": "memo",
        "reports/2026-12-09/soxl-report-2026-12-09.pdf": "p",
    }
    make(e, memo, "other")
    r = ecc.load(dt.date(2026, 12, 22), e, tmp_path, pdf)
    assert (r["date"], r["text"], r["source"], r["old"]) == ("2026-12-14", "pdf:new", "ECC", False)
    r = ecc.load(dt.date(2026, 12, 10), e, tmp_path, pdf)  # never a report after the day
    assert (r["date"], r["text"]) == ("2026-12-09", "memo")  # memo wins over the PDF
    assert ecc.load(dt.date(2027, 1, 5), e, tmp_path, pdf)["old"]


def test_copy_is_used_without_an_ecc_checkout(tmp_path):
    own = tmp_path / "own"
    make(own, {"research/soxl_reports/2026-12-08/soxl-decision-memo.md": "copy"})
    r = ecc.load(dt.date(2026, 12, 22), tmp_path / "absent", own, pdf)
    assert (r["source"], r["text"]) == ("copy", "copy")
    with pytest.raises(RuntimeError):
        ecc.load(dt.date(2026, 12, 1), None, own, pdf)
