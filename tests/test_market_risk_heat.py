import datetime as dt
import json

import pytest

from market_risk import explain, heat


def bars(closes, volume=100):
    start = dt.date(2026, 1, 1)
    return [
        {"date": (start + dt.timedelta(i)).isoformat(), "close": c, "volume": volume}
        for i, c in enumerate(closes)
    ]


def test_check_computes_averages_gap_and_volume():
    b = bars([10.0] * 200 + [10, 10, 10, 10, 15])
    b[-1]["volume"] = 50
    h = heat.check(b, b[-1]["date"], 15.0)
    assert (h["ma5"], h["ma20"], h["gap20_pct"]) == (11.0, 10.25, 46.34)
    assert heat.sharp(h) == "단기 급등" and heat.sharp(h | {"rarer_pct": 50}) is None
    assert h["gap5_pct"] == 36.36 and h["volume_ratio"] == 0.5 and h["rarer_pct"] == 0
    text = " ".join(explain.heat(h))
    assert "위로 벌어진 날은 0%" in text and "0.50배" in text and "적게" in text


def test_day_move_is_compared_with_its_own_past_year():
    b = bars([10.0, 10.5] * 130 + [9.0])
    h = heat.check(b, b[-1]["date"])
    assert h["day_pct"] == -14.29 and h["day_rarer_pct"] == 0
    assert heat.day_sharp(h) == "하루 급락"
    assert heat.day_sharp(h | {"day_rarer_pct": 11}) is None
    assert heat.day_sharp(h | {"day_rarer_pct": None}) is None


def test_check_refuses_bars_that_do_not_match_the_brief():
    b = bars([10.0] * 30)
    with pytest.raises(RuntimeError, match="do not reach"):
        heat.check(b, "2027-01-01")
    with pytest.raises(RuntimeError, match="differs"):
        heat.check(b, b[-1]["date"], 12.0)
    assert heat.check(b, b[-1]["date"])["rarer_pct"] is None


def test_parse_chart_adjusts_and_drops_empty_rows():
    res = {
        "meta": {"gmtoffset": -18000},
        "timestamp": [1797863400, 1797949800],
        "indicators": {
            "quote": [{"close": [20.0, None], "volume": [5, None]}],
            "adjclose": [{"adjclose": [19.0, None]}],
        },
    }
    rows = heat.parse_chart(json.dumps({"chart": {"result": [res]}}))
    assert rows == [{"date": "2026-12-21", "close": 19.0, "volume": 5}]


def test_soxx_against_its_200_day_average():
    b = bars([100.0] * 199 + [120])
    x = heat.long_trend(b, b[-1]["date"])
    assert x == {"close": 120.0, "ma200": 100.1, "gap_pct": 19.88}
    with pytest.raises(RuntimeError, match="fewer than 200"):
        heat.long_trend(b[1:], b[-1]["date"])
