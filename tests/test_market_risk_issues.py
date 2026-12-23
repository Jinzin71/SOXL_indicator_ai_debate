import copy
import datetime as dt
import json

import pytest

from market_risk import __main__ as cli
from market_risk import issues

DAY = dt.date(2026, 12, 24)
SHARP = {"soxl": {"heat": {"day_pct": -13.77, "day_rarer_pct": 9}}}
CALM = {"soxl": {"heat": {"day_pct": -1.0, "day_rarer_pct": 40}}}


def issue(name, **kw):
    return {
        "id": name, "title": name, "beat": "rates", "importance": "normal", "status": "open",
        "latest": "사실", "latest_date": "2026-12-22", "source": "https://example.com", "next": "",
    } | kw  # fmt: skip


def saved(*rows):
    return {"date": "2026-12-23", "issues": [r | {"opened": "2026-12-14"} for r in rows]}


def new(*rows, **kw):
    return {"searched": dict.fromkeys(issues.BEATS, "새 쟁점 없음"), "issues": list(rows)} | kw


def test_renewal_dates_the_list_and_keeps_the_opening_day(tmp_path):
    out = issues.renew(saved(issue("a")), new(issue("b"), issue("a")), DAY, tmp_path, CALM)
    assert out["date"] == "2026-12-24" and out["deep"] is None
    assert [(x["id"], x["opened"]) for x in out["issues"]] == [
        ("b", "2026-12-24"),
        ("a", "2026-12-14"),
    ]


def test_every_area_must_be_searched(tmp_path):
    n = new(issue("a"))
    n["searched"]["regulation"] = " "
    with pytest.raises(ValueError, match="regulation"):
        issues.renew(saved(), n, DAY, tmp_path)


def test_an_open_issue_cannot_vanish_silently(tmp_path):
    old = saved(issue("a"), issue("b"))
    with pytest.raises(ValueError, match="missing from the renewal.*'b'"):
        issues.renew(old, new(issue("a")), DAY, tmp_path)
    with pytest.raises(ValueError, match="closed_reason"):
        issues.renew(old, new(issue("a"), issue("b", status="closed")), DAY, tmp_path)
    done = issue("b", status="closed", closed_reason="결정됨")
    out = issues.renew(old, new(issue("a"), done), DAY, tmp_path)
    assert out["issues"][1]["closed"] == "2026-12-24"
    later = issues.renew(out, new(issue("a")), DAY + dt.timedelta(days=1), tmp_path)
    assert [x["id"] for x in later["issues"]] == ["a", "b"]  # remembered for a while
    assert "[b]" not in issues.summary(later)
    much_later = issues.renew(out, new(issue("a")), DAY + dt.timedelta(days=90), tmp_path)
    assert [x["id"] for x in much_later["issues"]] == ["a"]


@pytest.mark.parametrize(
    "bad",
    [
        {"latest_date": "2026-12-25"},  # after the report
        {"latest_date": "2026-12-20"},  # older than what is saved
        {"latest_date": "어제"},
        {"beat": "weather"},
        {"source": ""},
    ],
)
def test_bad_issue_is_refused(tmp_path, bad):
    with pytest.raises(ValueError, match="issue a"):
        issues.renew(saved(issue("a")), new(issue("a", **bad)), DAY, tmp_path)


def test_number_of_open_issues_is_bounded(tmp_path):
    many = [issue(f"i{n}") for n in range(issues.MAX_OPEN + 1)]
    for rows in ([], many):
        with pytest.raises(ValueError, match="open issues"):
            issues.renew(saved(), new(*rows), DAY, tmp_path)


def test_sharp_day_or_important_new_issue_needs_a_deep_look(tmp_path):
    old, plain = saved(issue("a")), new(issue("a"))
    with pytest.raises(ValueError, match="-13.77%"):
        issues.renew(old, plain, DAY, tmp_path, SHARP)
    high = new(issue("a"), issue("b", importance="high"))
    with pytest.raises(ValueError, match="new important issue: b"):
        issues.renew(old, high, DAY, tmp_path, CALM)
    issues.renew(old, high, DAY, tmp_path)  # the weekly research is itself the deep look
    issues.renew(old, new(issue("a", importance="high")), DAY, tmp_path, CALM)  # not new

    deep = {"topic": "법안", "file": "research/soxl_deep/x.md"}
    with pytest.raises(ValueError, match="not found"):
        issues.renew(old, plain | {"deep": deep}, DAY, tmp_path, SHARP)
    (tmp_path / "research/soxl_deep").mkdir(parents=True)
    (tmp_path / deep["file"]).write_text("조사", encoding="utf-8")
    assert issues.renew(old, plain | {"deep": deep}, DAY, tmp_path, SHARP)["deep"] == deep
    skipped = {"skipped": "검색 실패"}
    assert issues.renew(old, plain | {"deep": skipped}, DAY, tmp_path, SHARP)["deep"] == skipped


def test_sharp_day_without_the_past_year_and_with_an_old_briefing():
    t = {"technical": {"change_pct_1d": 11.0}}
    assert issues.sharp_day({"soxl": t})
    assert not issues.sharp_day({"soxl": {"technical": {"change_pct_1d": -9.0}}})
    assert not issues.sharp_day({"soxl": SHARP["soxl"] | {"stale": True}})
    assert not issues.sharp_day({"soxl": None})


def test_seed_is_a_valid_list(tmp_path):
    seed = issues.load(tmp_path / "absent.json")
    day = dt.date.fromisoformat(seed["date"])
    again = issues.renew(seed, copy.deepcopy(seed) | {"deep": None}, day, tmp_path)
    assert again["issues"] == seed["issues"]


def test_command_saves_the_list_and_dates_the_card(tmp_path, capsys):
    state = tmp_path / "state/market_risk/issues.json"
    issues.save(state, saved(issue("a")))
    snap, n = tmp_path / "snapshot.json", tmp_path / "new.json"
    snap.write_text(json.dumps(CALM | {"report_date": "2026-12-24"}), "utf-8")
    n.write_text(json.dumps(new()), "utf-8")
    args = ["issues", "--new", str(n), "--state", str(state), "--snapshot", str(snap)]
    assert cli.main(args) == 2 and "NOT SAVED" in capsys.readouterr().err
    assert issues.load(state)["date"] == "2026-12-23"  # a refused renewal changes nothing
    n.write_text(json.dumps(new(issue("a"))), "utf-8")
    assert cli.main(args) == 0
    assert issues.load(state)["date"] == "2026-12-24"
    assert json.loads(snap.read_text("utf-8"))["issues"] == {"date": "2026-12-24", "deep": None}
