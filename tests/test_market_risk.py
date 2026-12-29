import datetime as dt
import json

from market_risk import collect, fetch, history, judge


def test_judge_levels():
    calm = {
        "hy_change_bp": -18,
        "hy_level": 3.71,
        "vix": 17.39,
        "vx2": 20.41,
        "spx": 7301,
        "ma50": 6980,
        "spx_chg_pct": 1.46,
    }
    assert judge.judge(calm)["level"] == "완화"
    stress = {
        "hy_change_bp": 35,
        "hy_level": 4.8,
        "vix": 30,
        "vx2": 26,
        "spx": 6500,
        "ma50": 6900,
        "spx_chg_pct": -2.5,
    }
    assert judge.judge(stress)["level"] == "위험"
    assert judge.judge({**calm, "vx2": None})["level"] == "보류"


def test_parse_fred_skips_dots():
    raw = b"observation_date,BAMLH0A0HYM2,BAMLH0A3HYC\n2026-12-16,3.89,13.70\n2026-12-17,.,13.54\n"
    out = fetch.parse_fred(raw)
    assert out["BAMLH0A0HYM2"] == [(dt.date(2026, 12, 16), 3.89)]
    assert out["BAMLH0A3HYC"][-1] == (dt.date(2026, 12, 17), 13.54)


def test_parse_vx_monthly_only_and_second_month():
    raw = (
        b"Product,Symbol,Expiration Date,Price\nVX,VX51/Z6,2026-12-23,19.6035\n"
        b"VX,VX/F7,2027-01-20,19.6035\nVX,VX/G7,2027-02-17,20.4094\nVXM,VXM/F7,2027-01-20,1\n"
    )
    curve = fetch.parse_vx(raw)
    assert [c[0] for c in curve] == ["VX/F7", "VX/G7"]
    assert fetch.second_month(curve, dt.date(2026, 12, 18))[0] == "VX/G7"
    assert collect.vx_label("VX/G7", dt.date(2026, 12, 19)) == ("27년 2월물", "2월물")


def test_parse_cboe_vix():
    raw = b"DATE,OPEN,HIGH,LOW,CLOSE\n12/17/2026,21,22,20,20.38\n12/18/2026,20,20,17,17.39\n"
    assert fetch.parse_cboe_vix(raw)[-1] == (dt.date(2026, 12, 18), 17.39)


def test_vol_stats_after_inversion():
    rows = [("a", 23.6, 22.9), ("b", 20.9, 21.3), ("c", 17.4, 20.4)]
    s = collect.vol_stats(rows)
    assert s["title"] == "VIX 역전 해소 2거래일째" and s["inversion_days"] == 0


def test_seed_history_counts():
    h = history.load(history.SEED.parent / "missing.json")
    assert history.counts(h) == {"완화": 2, "주의": 8, "경계": 8, "위험": 6, "보류": 2}


def test_build_end_to_end_offline():
    days = [dt.date(2026, 9, 1) + dt.timedelta(days=i) for i in range(110)]
    days = [d for d in days if d.weekday() < 5]

    def fred_csv(sid, base):
        ds = days[:-1] if sid == "SP500" else days  # FRED posts the S&P 500 a day later
        rows = [f"{d.isoformat()},{base + i * 0.01:.2f}" for i, d in enumerate(ds)]
        return ("observation_date," + sid + "\n" + "\n".join(rows) + "\n").encode()

    def get(url):
        if "fredgraph" in url:
            sid = url.split("id=")[1]
            base = {"SP500": 7000, "NASDAQCOM": 24000, "DCOILWTICO": 80, "DGS10": 4.5}.get(sid, 4)
            return fred_csv(sid, base)
        if "VIX_History" in url:
            rows = [
                f"{d.month:02d}/{d.day:02d}/{d.year},1,1,1,{18 + (i % 3)}"
                for i, d in enumerate(days)
            ]
            return ("DATE,OPEN,HIGH,LOW,CLOSE\n" + "\n".join(rows) + "\n").encode()
        if "settlement" in url:
            return (
                b"Product,Symbol,Expiration Date,Price\nVX,VX/F7,2027-01-20,19.6\n"
                b"VX,VX/G7,2027-02-17,20.4\n"
            )
        raise AssertionError(url)

    snap = collect.build(dt.datetime(2026, 12, 19, 0, 0, tzinfo=dt.UTC), get=get)
    assert snap["vx2_symbol"] == "VX/G7" and len(snap["vix"]) == 3
    assert snap["judgment"]["level"] in judge.LEVELS
    assert snap["quotes"]["ust10"]["date"] == days[-1].isoformat()
    assert snap["session"] == days[-1].isoformat()
    assert snap["quotes"]["spx"]["date"] == days[-2].isoformat()


def _chart(rows):
    ny = fetch.NEW_YORK
    return json.dumps(
        {
            "chart": {
                "result": [
                    {
                        "timestamp": [
                            int(dt.datetime(2026, 12, d, h, m, tzinfo=ny).timestamp())
                            for d, h, m, _ in rows
                        ],
                        "indicators": {"quote": [{"close": [c for *_, c in rows]}]},
                    }
                ]
            }
        }
    ).encode()


WTI_ROWS = [(21, 0, 0, 81.94), (22, 0, 0, 84.34), (23, 0, 0, 81.29), (23, 20, 43, 81.38)]


def test_wti_futures_drops_the_running_session():
    now = dt.datetime(2026, 12, 24, 0, 47, tzinfo=dt.UTC)  # 19:47 New York on the 23rd
    got = fetch.parse_wti_futures(_chart(WTI_ROWS), now)
    assert got[-2:] == [(dt.date(2026, 12, 22), 84.34), (dt.date(2026, 12, 23), 81.29)]
    midday = dt.datetime(2026, 12, 23, 17, 0, tzinfo=dt.UTC)  # the 23rd is still trading
    assert fetch.parse_wti_futures(_chart(WTI_ROWS[:3]), midday)[-1][0] == dt.date(2026, 12, 22)


def test_wti_series_prefers_futures_and_falls_back_to_spot():
    now = dt.datetime(2026, 12, 24, 0, 47, tzinfo=dt.UTC)
    spot = b"observation_date,DCOILWTICO\n2026-12-14,77.0\n2026-12-15,76.0\n"

    def get(url):
        return spot if "fred" in url else _chart(WTI_ROWS)

    def yahoo_down(url):
        if "fred" in url:
            return spot
        raise OSError("429")

    start = dt.date(2026, 12, 1)
    series, source = fetch.wti_series(start, now, get=get)
    assert (source, series[-1]) == ("Yahoo", (dt.date(2026, 12, 23), 81.29))
    series, source = fetch.wti_series(start, now, get=yahoo_down, sleep=lambda _: None)
    assert (source, series[-1]) == ("FRED", (dt.date(2026, 12, 15), 76.0))


def _null_day_chart(rows, price, change):
    """What Yahoo sends in the evening: the finished day's row is empty, meta describes the next."""
    body = json.loads(_chart(rows))
    res = body["chart"]["result"][0]
    res["meta"] = {
        "regularMarketPrice": price,
        "fulldayChange": change,
        "regularMarketTime": res["timestamp"][-1],
    }
    return json.dumps(body).encode()


EMPTY_28TH = [(23, 0, 0, 81.29), (24, 9, 30, 80.93), (28, 0, 0, None), (28, 19, 55, 80.14)]


def test_wti_futures_recovers_an_empty_finished_day_from_the_quote():
    now = dt.datetime(2026, 12, 29, 0, 51, tzinfo=dt.UTC)  # 19:51 New York on the 28th
    got = fetch.parse_wti_futures(_null_day_chart(EMPTY_28TH, 80.14, 0.25), now)
    assert got[-2:] == [(dt.date(2026, 12, 24), 80.93), (dt.date(2026, 12, 28), 79.89)]


def test_wti_futures_quote_is_not_used_for_an_older_empty_day():
    rows = [(23, 0, 0, 81.29), (24, 9, 30, None), (28, 0, 0, 79.89), (28, 19, 55, 80.14)]
    now = dt.datetime(2026, 12, 29, 0, 51, tzinfo=dt.UTC)
    got = fetch.parse_wti_futures(_null_day_chart(rows, 80.14, 0.25), now)
    assert [d.day for d, _ in got] == [23, 28]


def test_wti_series_retries_yahoo_before_the_spot_price():
    now = dt.datetime(2026, 12, 24, 0, 47, tzinfo=dt.UTC)
    calls = []

    def get(url):
        if "fred" in url:
            return b"observation_date,DCOILWTICO\n2026-12-15,76.0\n"
        calls.append(url)
        if len(calls) < 3:
            raise OSError("429")
        return _chart(WTI_ROWS)

    _, source = fetch.wti_series(dt.date(2026, 12, 1), now, get=get, sleep=lambda _: None)
    assert source == "Yahoo"


def test_parse_vx_page():
    html = (
        b"<h3>Settlement Prices for 2026-12-18</h3><table><tr><td>VX51/Z6 - 2026-12-23</td>"
        b"<td>19.6035*</td></tr><tr><td>VX/F7 - 2027-01-20</td><td>19.6035</td></tr>"
        b"<tr><td>VX/G7 - 2027-02-17</td><td>20.4094</td></tr></table><h4>VXM - mini</h4>"
        b"<td>VXM/F7 - 2027-01-20</td><h3>Settlement Prices for 2026-12-17</h3>"
        b"<td>VX/F7 - 2027-01-20</td><td>20.7277</td><td>VX/G7 - 2027-02-17</td><td>21.2989</td>"
    )
    page = fetch.parse_vx_page(html)
    assert page[dt.date(2026, 12, 18)][-1] == ("VX/G7", dt.date(2027, 2, 17), 20.4094)
    assert page[dt.date(2026, 12, 17)][0][2] == 20.7277


def test_retry_waits_then_succeeds():
    import urllib.error

    calls = []

    def get(url):
        calls.append(url)
        if len(calls) < 3:
            raise urllib.error.HTTPError(url, 403, "Forbidden", None, None)
        return b"ok"

    assert fetch._retry("https://x/y", get, sleep=lambda s: None) == b"ok"
    assert len(calls) == 3


def test_fred_api_first_when_key_set():
    def get(url):
        assert "api.stlouisfed.org" in url
        return b'{"observations":[{"date":"2026-12-17","value":"7196.6"},{"date":"x","value":"."}]}'

    out = fetch.fred_series("SP500", get=get, env={"FRED_API_KEY": "k"})
    assert out == [(dt.date(2026, 12, 17), 7196.6)]


def test_gamma_flip_between_put_and_call_walls():
    from market_risk import gamma

    today = dt.date(2026, 12, 18)
    exp = dt.date(2027, 1, 15)
    chain = {
        "spot": 7300.0,
        "asof": "",
        "options": [(exp, False, 7000.0, 50000, 0.2), (exp, True, 7500.0, 50000, 0.15)],
    }
    f = gamma.flip(chain, today)
    assert f is not None and 7000 < f < 7500
    payload = json.dumps(
        {
            "timestamp": "t",
            "data": {
                "current_price": 7300,
                "options": [
                    {"option": "SPXW270115C07500000", "open_interest": 5, "iv": 0.15},
                    {"option": "SPX270115P07000000", "open_interest": 0, "iv": 0.2},
                ],
            },
        }
    ).encode()
    p = gamma.parse_chain(payload)
    assert p["options"] == [(exp, True, 7500.0, 5.0, 0.15)]


def test_chain_file_percent_iv():
    from market_risk import gamma

    raw = json.dumps(
        {
            "spot": 7300,
            "options": [
                {
                    "expiry": "2027-01-15",
                    "type": "put",
                    "strike": 7000,
                    "open_interest": 10,
                    "iv": 20,
                },
                {
                    "expiry": "2027-01-15",
                    "type": "C",
                    "strike": 7500,
                    "open_interest": 0,
                    "iv": 0.1,
                },
            ],
        }
    )
    c = gamma.load_chain_file(raw.encode())
    assert c["options"] == [(dt.date(2027, 1, 15), False, 7000.0, 10.0, 0.2)]


def test_clearstreet_chain_from_theo_price():
    from market_risk import clearstreet, gamma

    exp = "270115"
    rows = {}
    spot = 7300.0
    t = (dt.date(2027, 1, 15) - dt.date(2026, 12, 19)).days / 365
    for k, cp in ((7000, "P"), (7600, "C")):
        fwd = spot * __import__("math").exp((clearstreet.RATE - clearstreet.DIV) * t)
        theo = clearstreet._price(cp == "C", fwd, k, t, 0.18) * __import__("math").exp(
            -clearstreet.RATE * t
        )
        sym = f"SPXW  {exp}{cp}{k * 1000:08d}"
        rows[sym] = {
            "symbol": sym,
            "open_interest": 5000,
            "greeks": {"iv": "0", "theo_price": str(theo)},
        }
    chain = clearstreet.build_chain(rows, spot, dt.date(2026, 12, 19))
    assert len(chain["options"]) == 2
    assert all(abs(o["iv"] - 0.18) < 0.002 for o in chain["options"])
    f = gamma.flip(gamma.load_chain_file(json.dumps(chain).encode()), dt.date(2026, 12, 19))
    assert f is not None and 7000 < f < 7600


def test_nyse_holidays():
    from market_risk import uscal

    h = uscal.holidays(2026)
    for d in (
        "2026-01-01",
        "2026-01-19",
        "2026-02-16",
        "2026-04-03",
        "2026-05-25",
        "2026-06-19",
        "2026-07-03",
        "2026-09-07",
        "2026-11-26",
        "2026-12-25",
    ):
        assert dt.date.fromisoformat(d) in h
    assert dt.date(2027, 12, 31) not in uscal.holidays(2027)  # Jan 1 2028 is a Saturday
    assert dt.date(2027, 3, 26) in uscal.holidays(2027)  # Good Friday 2027
    assert uscal.is_trading_day(dt.date(2026, 12, 18))
    assert not uscal.is_trading_day(dt.date(2026, 12, 19))
    # Korean Saturday morning 2026-12-26 covers US Friday 12-25 (Christmas): skip
    now = dt.datetime(2026, 12, 25, 22, 23, tzinfo=dt.UTC)
    assert not uscal.is_trading_day(uscal.us_session_for_report(now))


def test_clearstreet_flip_belongs_to_the_latest_session():
    from market_risk import clearstreet

    def snap(session, report="2026-12-22"):
        return {"report_date": report, "session": session}

    # morning run: indicators end 12/18, the chain and the SPX level are from the 12/21 close
    s = clearstreet.apply_flip(snap("2026-12-18"), 7340.923, 7349.16, True, "x")
    assert s["session"] == "2026-12-21"
    assert (s["gamma"]["flip"], s["gamma"]["spot"]) == (7340.92, 7349.16)
    # no SPX level: never pair the new flip with the old close
    s = clearstreet.apply_flip(snap("2026-12-18"), 7340.92, 7301.33, False, "x")
    assert s["session"] == "2026-12-18" and "flip" not in s["gamma"]
    # indicators already current: nothing moves, the snapshot's own close is fine
    s = clearstreet.apply_flip(snap("2026-12-21"), 7340.92, 7349.16, False, "x")
    assert s["session"] == "2026-12-21" and s["gamma"]["flip"] == 7340.92
    # weekend and holiday gaps: a Sunday run and the day after Christmas
    s = clearstreet.apply_flip(snap("2026-12-18", "2026-12-20"), 7307.39, 7301.33, True, "x")
    assert s["session"] == "2026-12-18"
    s = clearstreet.apply_flip(snap("2026-12-23", "2026-12-26"), 7300.0, 7310.0, True, "x")
    assert s["session"] == "2026-12-24"
    assert "flip" not in clearstreet.apply_flip(snap("2026-12-21"), None, 1.0, True, "x")["gamma"]


def test_unusable_chain_falls_back_to_the_recorded_flip():
    from market_risk import clearstreet

    hist = {"gamma": {"2026-12-21": 7340.92}}
    assert clearstreet.usable_flip(7350.0, 5000, hist, "2026-12-21") == (7350.0, False)
    assert clearstreet.usable_flip(6000.0, 12, hist, "2026-12-21") == (7340.92, True)
    assert clearstreet.usable_flip(None, 0, hist, "2026-12-22") == (
        None,
        False,
    )  # never an older day


def test_explanations_follow_the_state():
    from market_risk import explain

    assert "전 등급 축소" in explain.credit({"hy": -15, "ccc": -31})[-1]
    assert "전 등급 확대" in explain.credit({"hy": 5, "ccc": 9})[-1]
    assert "혼조" in explain.credit({"hy": 5, "ccc": 0})[-1]

    def vix(inv, since):
        stats = {"inversion_days": inv, "since_inversion_end": since}
        return explain.vix(stats, "2월물")[-1]

    assert "역전 상태" in vix(3, 0)
    assert "역전 해소" in vix(0, 2)
    assert "평소 모양" in vix(0, 0)

    up = explain.gamma(7349.16, 7340.92, True)
    assert "상향 돌파" in up[2] and "뒤집힐" in up[-1]
    down = explain.gamma(7200, 7340.92, True)
    assert "하향 이탈" in down[2] and len(down) == 3
    assert "돌파" not in "".join(explain.gamma(7500, 7340.92, False))
    assert "이탈" not in "".join(explain.gamma(7200, 7340.92, False))
