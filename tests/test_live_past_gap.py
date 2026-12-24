"""A past session's row that Yahoo returns empty (decision record 30 addendum 3). On 2026-12-23
(run of 2026-12-24 00:31 UTC) the 12-22 row of SOXL, SOXX, QQQ and SPY was null while 12-23 was
complete: the row was dropped, the QQQ bear alert became UNKNOWN and SOXL's one-day change was
computed across two sessions (-9.47% instead of +4.98%). No network."""

import datetime as dt
import json
import urllib.parse as up
from pathlib import Path

import test_live_briefing as TB
from test_live_briefing import mock_market, ok_post, run, yahoo

from soxl_alert.live import data as D

root, cfg = TB.root, TB.cfg  # fixtures
GAP = dt.date(2026, 11, 5)  # the session before the mock market's last one (Friday 11-06)


def with_gap(base, symbols=("SOXL", "QQQ"), day=GAP, only=None, times=None):
    """Wrap a fake chart API: ``day``'s row of ``symbols`` has empty prices in the responses
    selected by ``only(query)`` (default: every response), at most ``times`` times per symbol."""
    seen = {}

    def get(url, timeout=30.0):
        p = base(url, timeout)
        sym = up.unquote(url.split("/chart/")[1].split("?")[0])
        qs = up.parse_qs(url.split("?")[1])
        if sym not in symbols or (only and not only(qs)):
            return p
        seen[sym] = seen.get(sym, 0) + 1
        if times is not None and seen[sym] > times:
            return p
        doc = json.loads(p)
        res = doc["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        for i, t in enumerate(res["timestamp"]):
            if dt.datetime.fromtimestamp(t, D.ET).date() == day:
                for k in ("open", "high", "low", "close"):
                    q[k][i] = None
                res["indicators"]["adjclose"][0]["adjclose"][i] = None
        return json.dumps(doc).encode()

    return get


def main_request(qs):
    return "period1" in qs


def brief_json(res):
    return json.loads(Path(res["json"]).read_text())


def test_a_past_empty_row_is_filled_from_the_range_response(root, cfg):
    m = mock_market()
    res = run(root, cfg, send=True, post=ok_post([]), getter=with_gap(yahoo(m), only=main_request))
    out = brief_json(res)
    frames, manifest = D.load(root)
    for key, sym in (("soxl", "SOXL"), ("qqq", "QQQ")):
        dates, c, _ = m[sym]
        assert frames[key].loc[str(GAP), "close_raw"] == round(float(c[-2]), 6)
        assert manifest["files"][f"{key}.csv"]["gap_fills"] == {str(GAP): "range_5d"}
        assert manifest["files"][f"{key}.csv"]["gaps"] == []
    assert out["bear_alert"]["state"] in ("ON", "OFF")
    c = m["SOXL"][1]
    assert out["facts"]["technical"]["change_pct_1d"] == round((c[-1] / c[-2] - 1) * 100, 2)
    assert len(res_attempts := out["fetch_attempts"]) == 1, res_attempts


def test_an_unfilled_past_row_is_fetched_again(root, cfg):
    g = with_gap(yahoo(mock_market()), times=3)  # main, range_5d and range_1mo of the 1st try
    res = run(root, cfg, send=True, post=ok_post([]), getter=g)
    out = brief_json(res)
    assert len(out["fetch_attempts"]) == 2
    assert out["bear_alert"]["state"] in ("ON", "OFF")
    assert out["facts"]["technical"]["change_pct_1d"] is not None


def test_a_row_that_stays_empty_is_reported_and_no_one_day_change_is_made(root, cfg):
    sent = []
    res = run(root, cfg, send=True, post=ok_post(sent), getter=with_gap(yahoo(mock_market())))
    out = brief_json(res)
    assert res["status"] == "BRIEFED"
    assert len(out["fetch_attempts"]) == 1 + len(D.REFETCH_WAITS)
    assert out["tickers"]["QQQ"]["gaps"] == [str(GAP)]
    assert out["bear_alert"]["state"] == "UNKNOWN"
    assert out["facts"]["technical"]["change_pct_1d"] is None
    assert any("11/05" in w and "SOXL" in w and "QQQ" in w for w in out["warnings"])
    assert "(전일 대비 확인 불가)" in out["message"]
