import datetime as dt
import json

import pytest

from market_risk import __main__ as cli
from market_risk import agentnews, explain, integrated, layout, macro, soxl, telegram

DAY = dt.date(2026, 12, 22)
NOW = dt.datetime(2026, 12, 22, 0, 47, tzinfo=dt.UTC)
GOOD = "# Finance / Macro 2026-12-22 00:00 UTC update\n[x](/finance/updates/2026-12-22-00/)\n"


def test_agentnews_accepts_only_the_exact_edition():
    assert agentnews.problem(GOOD, DAY) is None
    assert agentnews.problem("", DAY) == "empty response"
    assert "not found" in agentnews.problem(GOOD, dt.date(2026, 12, 23))
    assert "marker" in agentnews.problem("2026-12-22 06:00 UTC", DAY)
    assert "HTML" in agentnews.problem("<!doctype html>" + GOOD, DAY)
    other = GOOD + "/finance/updates/2026-12-21-18/"
    assert agentnews.problem(other, DAY) == "another edition: 2026-12-21-18"


def test_agentnews_missing_edition_says_why():
    def get(url):
        if url.endswith("archive.md"):
            return b"/finance/updates/2026-12-18-12/"
        return b"# old 2026-12-18 12:00 UTC"

    out = agentnews.edition(DAY, NOW, get)
    assert "2026-12-18 12:00" in out["error"] and "text" not in out
    ok = agentnews.edition(DAY, NOW, lambda url: GOOD.encode())
    assert ok["url"] == agentnews.edition_url(DAY)


CSV = b'Date,"2 Yr","10 Yr"\n12/21/2026,4.86,5.02\n12/18/2026,4.81,4.98\n'


def test_treasury_uses_the_newest_row_in_any_order():
    t = macro.treasury(DAY, lambda url: CSV)
    assert (t["date"], t["y2_chg_bp"], t["y10_chg_bp"], t["spread_bp"]) == ("2026-12-21", 5, 4, 16)


def test_monthly_yoy_matches_by_month_not_position(monkeypatch):
    s = [
        (dt.date(2025, 11, 1), 100.0),
        (dt.date(2026, 10, 1), 102.0),
        (dt.date(2026, 11, 1), 103.0),
    ]
    monkeypatch.setattr(macro.fetch, "fred_series", lambda *a, **k: s)
    assert macro.monthly("X", DAY, True)["yoy_pct"] == 3.0
    monkeypatch.setattr(macro.fetch, "fred_series", lambda *a, **k: s[1:])
    assert macro.monthly("X", DAY, True)["yoy_pct"] is None


def test_macro_failure_is_listed_not_raised(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(macro.fetch, "_retry", boom)
    m = macro.collect(DAY)
    assert "treasury: RuntimeError" in m["errors"]


def brief(as_of="2026-12-21", **kw):
    tech = dict(close=44.24, change_pct_1d=-2.28, e_upper=43.43, e_lower=32.1)
    tech |= dict(rsi=48.7, rsi_signal=48.8, sto_k=66.7, sto_d=48.2)
    return {
        "as_of": as_of,
        "final_stage": "NORMAL",
        "facts": {"technical": tech},
        "t7_barrier": {"up_pct": 53.8},
        "next_day": {
            "event_rate_pct": 42,
            "recent": {"event_rate_pct": 57, "up_rate_pct": 34, "down_rate_pct": 23},
        },
        "ma20_arithmetic": {"state": -1, "direction": "하락 중", "flip_days": 2},
        "swing_conditions": {"count": 0},
        "bear_alert": {"state": "OFF", "margin_pct": 0.0949},
        "message": "m",
    } | kw


def fake_git(days):
    def git(cmd, *args):
        if cmd == "ls-tree":
            return "\n".join(f"live/briefs/{d}.json" for d in days) + "\n"
        return json.dumps(brief(args[0].rsplit("/", 1)[-1].removesuffix(".json")))

    return git


def test_soxl_load_latest_up_to_the_session():
    git = fake_git(["2026-12-18.followup", "2026-12-18", "2026-12-21"])
    s = soxl.load("ref", "2026-12-21", git)
    assert s["as_of"] == "2026-12-21" and not s["stale"] and len(s["closes"]) == 2
    assert soxl.load("ref", "2026-12-22", git)["stale"]
    old = soxl.load("ref", "2026-12-20", git)  # never a briefing after the session
    assert old["as_of"] == "2026-12-18" and old["stale"]
    with pytest.raises(RuntimeError):
        soxl.load("ref", "2026-12-01", git)


def test_signals_and_agreement():
    s = soxl.compact(brief())
    sig = soxl.signals("완화", s)
    assert [x["tone"] for x in sig] == ["ok", "ref", "ok", "watch"]
    assert soxl.agreement(sig) == "경고는 없고 1개가 주의, 2개가 안정이야."  # model not counted
    on = soxl.compact(brief(bear_alert={"state": "ON", "margin_pct": -0.01}))
    assert "엇갈려" in soxl.agreement(soxl.signals("완화", on))
    none = soxl.signals("위험", None)
    assert [x["tone"] for x in none] == ["alarm", "none", "none", "none"]
    assert "자료가 없는 신호가 3개" in soxl.agreement(none)
    bare = soxl.signals("완화", soxl.compact({"as_of": "2026-12-21"}))
    assert [x["tone"] for x in bare[1:]] == ["none"] * 3  # missing inputs never read as calm


def test_every_live_stage_is_known():
    from soxl_alert.live.debate import STAGES

    assert set(STAGES) == set(soxl.STAGES)


def test_explain_soxl_follows_the_state():
    s = soxl.compact(brief())
    assert "많이 오른 자리" in explain.soxl(s)[0] and "RSI" in explain.soxl(s)[1]
    assert len(explain.soxl({"technical": {}})) == 1


NARR = {k: "짧은 문장이야." for k in cli.NARRATIVE_KEYS + cli.INTEGRATED_KEYS}


MARKET = {
    "oas_date": "2026-12-18",
    "oas": {k: [("2026-12-11", 3.65), ("2026-12-18", 3.52)] for k in ("hy", "bb", "b", "ccc")},
    "vix": [("2026-12-18", 14.8, 19.6), ("2026-12-21", 15.5, 19.0)],
    "vol_stats": {
        "title": "VIX 역전 해소 8거래일째",
        "inversion_days": 0,
        "since_inversion_end": 8,
    },
    "vx2_label": "27년 2월물",
    "vx2_short": "2월물",
}
ALBUM = ["integrated.png", "market.png", "reading.png", "soxl.png", "risk.png"]


def snapshot(s):
    q = {"last": 7393.4, "chg_pct": -0.34, "date": "2026-12-21"}
    spx = [(f"2026-12-{d}", 7400.0 + d, 7390.0) for d in (15, 16, 17, 18, 21)]
    return MARKET | {
        "quotes": {"spx": q, "nasdaq": q, "wti": q, "ust10": q | {"last": 5.07, "chg_bp": 3}},
        "spx_ma": spx,
        "report_date": "2026-12-22",
        "session": "2026-12-21",
        "judgment": {"level": "완화"},
        "soxl": s,
        "agentnews": {"error": "글이 없음"},
        "ecc": {"date": "2026-12-14", "old": False},
        "macro": {"errors": []},
    }


@pytest.mark.parametrize("with_soxl", [True, False])
def test_card_renders_with_and_without_sources(tmp_path, with_soxl):
    s = None
    if with_soxl:
        s = soxl.load("ref", "2026-12-21", fake_git(["2026-12-18", "2026-12-21"]))
    snap = snapshot(s)
    names = integrated.draw(snap, NARR, tmp_path)
    assert names[:2] == ["integrated.png", "market.png"]
    assert all((tmp_path / n).stat().st_size > 10_000 for n in names)
    text = integrated.caption(snap, NARR)
    assert ("SOXL $44.24" in text) is with_soxl and len(text) < telegram.CAPTION_MAX
    assert "변동 경보" not in text


def test_the_album_is_five_images(tmp_path):
    snap = snapshot(soxl.compact(brief()) | {"closes": [], "stale": False})
    snap["soxl"]["heat"] = {
        "ma5": 40.14, "ma20": 37.77, "gap5_pct": 10.21, "gap20_pct": 17.14,
        "rarer_pct": 15, "volume_ratio": 0.67, "day_pct": -2.28, "day_rarer_pct": 31,
    }  # fmt: skip
    snap["soxl"]["soxx"] = {"close": 147.52, "ma200": 162.61, "gap_pct": -9.28}
    names = integrated.draw(snap, NARR, tmp_path)
    assert names == ALBUM
    # without heat the indicators stay; without any SOXL data the page is left out
    del snap["soxl"]["heat"], snap["soxl"]["soxx"]
    assert [x.name for x in integrated.sheets(snap, NARR)] == ALBUM
    snap["soxl"] = None
    assert "soxl.png" not in [x.name for x in integrated.sheets(snap, NARR)]


def test_more_to_know_closes_the_overnight_news(monkeypatch):
    from market_risk import render

    monkeypatch.setattr(render, "sheet", lambda stem, title, sub, blocks, level: blocks)

    def news(narr):
        section = render.market(snapshot(None), NARR | {"news_1": "가", "news_2": "나"} | narr, [])[
            1
        ]
        return [i.s for i in section.items if isinstance(i, layout.Text)]

    assert news({})[-2:] == ["가", "나"]
    assert news({"agent_1": "다", "agent_2": "라"})[-5:] == ["가", "나", "더 알아둘 것", "다", "라"]


def test_the_market_page_holds_two_lines_for_every_sentence():
    from market_risk import render

    long = (
        "가나다라 마바사아 자차카타 파하가나 다라마바 사아자차 카타파하 가나다라 마바사아 자차카타"
    )
    keys = [f"news_{i}" for i in (1, 2, 3)] + ["agent_1", "agent_2"]
    keys += [f"issue_{i}" for i in (1, 2, 3)]
    snap, narr = snapshot(None), NARR | dict.fromkeys(keys, long)
    assert len(render.market(snap, narr, [integrated._issues(snap, narr)[0]])) == 1


def test_a_crash_day_is_not_called_calm(tmp_path):
    h = {"ma5": 41.74, "ma20": 37.51, "gap5_pct": -8.61, "gap20_pct": 1.69, "rarer_pct": 21}
    h |= {"volume_ratio": 0.89, "day_pct": -13.77, "day_rarer_pct": 9}  # the 2026-12-22 session

    def tile(x):
        left, value = integrated._heat_row({"heat": x}).items
        return [left.items[0].s, value.s, left.items[1].s]

    assert tile(h)[1] == "하루 급락" and "하루에 14% 내렸어" in tile(h)[2]
    assert tile(h | {"day_pct": -2.0, "day_rarer_pct": 31})[1] == "급등·급락 아님"
    assert tile(h | {"rarer_pct": 10, "day_rarer_pct": 31})[1] == "단기 급락 상태"
    up = h | {"day_pct": 19.3, "day_rarer_pct": 3}  # a jump while still under the 5-day average
    assert tile(up)[1] == "하루 급등" and "5일 평균보다 9% 낮아" in tile(up)[2]


def test_issue_card_shows_the_renewal_day_and_the_deep_look():
    def texts(card):
        from market_risk.layout import Text

        return [i.s for i in card.items if isinstance(i, Text)]

    narr = NARR | {f"deep_{i}": f"깊게 {i}" for i in (1, 2, 3)}
    deep = {"topic": "수출통제 법안", "file": "x.md"}
    snap = snapshot(None) | {"issues": {"date": "2026-12-22", "deep": deep}}
    card, look = integrated._issues(snap, narr)
    assert texts(card)[1] == "12/22 갱신"
    assert texts(look)[1:] == ["수출통제 법안", "깊게 1", "깊게 2", "깊게 3"]
    snap["issues"] = {"date": "2026-12-21", "deep": None}
    card, look = integrated._issues(snap, narr)
    assert "오늘은 갱신하지 못했어" in texts(card)[1] and look is None
    assert texts(integrated._issues(snapshot(None), narr)[0])[1] == "12/14 조사 기준"


def test_cover_refuses_a_sentence_that_is_too_long(tmp_path):
    with pytest.raises(integrated.TextTooWide, match="room for about"):
        integrated.draw(snapshot(None), NARR | {"overall_title": "가" * 90}, tmp_path)


def test_research_model_is_shown_only_when_it_warns():
    assert soxl.model_warning(soxl.compact(brief())) is None
    assert "경고" in soxl.model_warning(soxl.compact(brief(final_stage="WARNING")))


def test_up_is_red_and_down_is_blue():
    from market_risk import layout, render

    assert render._move(0.66, ".2f", "%") == ("▲ 0.66%", layout.UP)
    assert render._move(-0.15, ".2f", "%p") == ("▼ 0.15%p", layout.DOWN)
    assert render._move(0.0, ".2f", "%")[0].startswith("보합")


def test_history_goes_out_only_when_the_level_changes():
    from market_risk import render

    days = {"2026-12-18": "완화", "2026-12-19": "완화"}
    assert not render.level_changed({"days": days})
    assert render.level_changed({"days": days | {"2026-12-22": "주의"}})


def test_long_content_continues_on_a_second_image(tmp_path):
    from market_risk import layout

    blocks = [layout.Stack([layout.Text("긴 글 " * 120, 34)]) for _ in range(4)]
    names = layout.render(tmp_path, "p", "제목", "부제", blocks)
    assert len(names) > 1 and names[1] == "p_2.png"


@pytest.mark.parametrize("spot", [7403.0, 7393.0, 7500.0, 7200.0, None])
def test_the_three_risk_indicators_fit_one_image(spot):
    from market_risk import render

    snap = snapshot(None)
    if spot:  # else the longer 50-day text stands in for the gamma flip
        snap["gamma"] = {"spot": spot, "flip": 7400.0}
        snap["gamma_series"] = [("2026-12-18", 7410.0, 7400.0), ("2026-12-21", spot, 7400.0)]
    for first, last in ((3.65, 3.52), (3.52, 3.65)):
        snap["oas"] = {k: [("2026-12-11", first), ("2026-12-18", last)] for k in snap["oas"]}
        assert len(render.risk(snap)) == 1


def test_pages_are_as_few_and_as_even_as_possible():
    from market_risk import layout

    gap = layout.SECTION_GAP
    assert layout._split([500 - gap, 500 - gap, 900 - gap, 100 - gap], 1000) == [0, 0, 1, 1]
    # filling up in order would leave the last block alone on its image
    assert layout._split([500 - gap, 300 - gap, 200 - gap, 100 - gap], 1000) == [0, 1, 1, 1]
    assert layout._split([3000, 100], 1000) == [0, 1]  # a block taller than a page still goes out
    assert layout._split([], 1000) == []


def _contrast(a, b):
    from matplotlib.colors import to_rgb

    def lum(c):
        r, g, b = (x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in to_rgb(c))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_every_text_colour_is_readable():
    from market_risk import layout, render

    for level in render.ORDER:
        bg, ink, quiet = layout.FIELD[level]
        assert _contrast(bg, ink) >= 4.5 and _contrast(bg, quiet) >= 4.5, level
        assert _contrast(layout.BG, render.LEVEL[level]) >= 4.5, level
    for color in (layout.INK, layout.SUB, layout.UP, layout.DOWN):
        assert _contrast(layout.BG, color) >= 4.5, color
    assert _contrast(layout.BG, layout.LINE_B) >= 3  # large bold legend text and lines
    assert _contrast(layout.STALE_BG, layout.STALE_INK) >= 4.5


def test_watch_line_is_split_into_time_and_event():
    m = integrated.WHEN.match
    assert m("12/31 04:00 연준 회의록").groups() == ("12/31 04:00", "연준 회의록")
    assert m("1/1 수출통제 법 발효").groups() == ("1/1", "수출통제 법 발효")
    assert m("1/8(금) 22:30 고용").groups() == ("1/8(금) 22:30", "고용")
    assert m("날짜 미정 서명 여부").groups() == ("날짜 미정", "서명 여부")
    assert m("연준 회의록") is None  # shown whole, without a time column


def test_a_long_price_stays_on_one_line():
    s = soxl.compact(brief()) | {"stale": False}
    s["technical"]["close"] = 1137.2
    price = integrated._close(s, None).items[1].items[0]
    price.height(integrated.PRICE_W)
    assert price.lines == ["$1,137.20"]


def test_album_is_one_message_with_one_caption(tmp_path, monkeypatch):
    sent = {}
    monkeypatch.setattr(
        telegram, "_post", lambda m, body, ctype, env=None: sent.update(m=m, b=body) or {"ok": True}
    )
    paths = []
    for i in range(3):
        p = tmp_path / f"{i}.png"
        p.write_bytes(b"x")
        paths.append(p)
    telegram.send_album(paths, "요약", {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "1"})
    assert sent["m"] == "sendMediaGroup"
    assert sent["b"].count(b'"type": "photo"') == 3 and sent["b"].decode().count('"caption"') == 1


def chat_ids_posted(monkeypatch, failing=()):
    posted = []

    def post(method, body, ctype, env=None):
        chat = json.loads(body)["chat_id"]
        posted.append(chat)
        if chat in failing:
            raise RuntimeError("Telegram sendMessage HTTP 400: Bad Request: chat not found")
        return {"ok": True}

    monkeypatch.setattr(telegram, "_post", post)
    return posted


def chat_env(ids):
    return {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": ids}


@pytest.mark.parametrize(
    "ids, sent", [("11", ["11"]), ("11,22", ["11", "22"]), (" 11 , -22,,11, ", ["11", "-22"])]
)
def test_every_comma_separated_chat_gets_the_message(monkeypatch, ids, sent):
    posted = chat_ids_posted(monkeypatch)
    telegram.send_message("x", chat_env(ids))
    assert posted == sent


def test_album_goes_to_every_chat(tmp_path, monkeypatch):
    bodies = []
    monkeypatch.setattr(
        telegram, "_post", lambda m, body, ctype, env=None: bodies.append(body) or {"ok": True}
    )
    p = tmp_path / "a.png"
    p.write_bytes(b"x")
    telegram.send_album([p, p], "요약", chat_env("11,22"))
    assert [b'name="chat_id"\r\n\r\n11' in b for b in bodies] == [True, False]
    assert b'name="chat_id"\r\n\r\n22' in bodies[1]


def test_one_bad_chat_does_not_block_the_others(monkeypatch, capsys):
    posted = chat_ids_posted(monkeypatch, failing={"111"})
    telegram.send_message("x", chat_env("111,222"))
    assert posted == ["111", "222"]
    err = capsys.readouterr().err
    assert "recipient 1 of 2" in err and "111" not in err


@pytest.mark.parametrize("ids", ["11", "11,22"])
def test_send_raises_when_nobody_got_it(monkeypatch, ids):
    chat_ids_posted(monkeypatch, failing={"11", "22"})
    with pytest.raises(RuntimeError, match="chat not found"):
        telegram.send_message("x", chat_env(ids))


@pytest.mark.parametrize("ids", ["", " , "])
def test_send_needs_a_chat_id(ids):
    with pytest.raises(RuntimeError, match="not set"):
        telegram.send_message("x", chat_env(ids))


@pytest.mark.parametrize(
    "date, moved", [("2026-12-18", True), ("2026-12-17", False), ("2026-12-21", False)]
)
def test_spx_card_moves_only_across_one_session(date, moved):
    from market_risk import clearstreet

    snap = {"quotes": {"spx": {"last": 7301.33, "chg_pct": 1.46, "date": date}}}
    clearstreet.refresh_quote(snap, "spx", 7349.16, dt.date(2026, 12, 21))
    q = snap["quotes"]["spx"]
    assert (q["last"] == 7349.16) is moved
    if moved:
        assert q["date"] == "2026-12-21" and round(q["chg_pct"], 2) == 0.66


def nasdaq_snapshot(date="2026-12-21"):
    q = {"last": 25017.28, "chg_pct": 0.52, "date": date}
    return {"session": "2026-12-22", "quotes": {"nasdaq": q}}


def test_nasdaq_card_moves_to_the_session_close(monkeypatch):
    from market_risk import heat

    bars = [{"date": "2026-12-21", "close": 25017.28}, {"date": "2026-12-22", "close": 24745.98}]
    monkeypatch.setattr(heat, "download", lambda symbol: bars)
    snap = nasdaq_snapshot()
    cli.add_nasdaq(snap)
    q = snap["quotes"]["nasdaq"]
    assert (q["last"], q["date"], round(q["chg_pct"], 2)) == (24745.98, "2026-12-22", -1.08)
    assert snap["nasdaq_error"] is None


def test_nasdaq_card_keeps_its_date_when_the_close_is_missing(monkeypatch):
    from market_risk import heat

    monkeypatch.setattr(heat, "download", lambda symbol: [{"date": "2026-12-21", "close": 1.0}])
    snap = nasdaq_snapshot()
    cli.add_nasdaq(snap)
    assert snap["quotes"]["nasdaq"]["date"] == "2026-12-21" and "reach" in snap["nasdaq_error"]
    cli.add_nasdaq(snap, 24745.98)  # typed in from a closing report
    assert snap["quotes"]["nasdaq"]["date"] == "2026-12-22" and snap["nasdaq_error"] is None
    old = nasdaq_snapshot("2026-12-18")  # the daily change would span two sessions
    cli.add_nasdaq(old, 24745.98)
    assert old["quotes"]["nasdaq"]["date"] == "2026-12-18" and old["nasdaq_error"]


def test_send_follows_the_page_list(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(telegram, "send_album", lambda paths, caption="": sent.append(paths))
    (tmp_path / "pages.json").write_text('["integrated.png", "daily.png"]', "utf-8")
    assert cli.main(["send", "--out", str(tmp_path)]) == 0
    assert sent == [[tmp_path / "integrated.png", tmp_path / "daily.png"]]


def test_a_missing_one_day_change_is_said_not_shown_as_a_number():
    from market_risk import integrated

    assert integrated._move(None, ".2f", "%")[0] == "전일 대비 확인 불가"
