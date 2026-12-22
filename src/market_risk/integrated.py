"""The first image of the daily message: every source read together (risk, SOXL, ECC, AgentNews).

Numbers and signal states are drawn from the snapshot by rule; the sentences are Claude's
(narrative.json). Text that does not fit its panel is an error, never clipped silently.
"""

from __future__ import annotations

import textwrap

from market_risk import explain, macro, soxl
from market_risk.render import (
    _SHIFT,
    BLUE,
    DOWN,
    GRID,
    INK,
    LEVEL,
    RED,
    SUB,
    UP,
    Canvas,
    _kdate,
    _line,
    _md,
    _sign,
    fx,
    fy,
)

SOXL_NOTE_H = 122  # room for the 'what it means' strip
ISSUES_H = 193  # the research panel between SOXL and AgentNews
HEIGHT = 1650 + SOXL_NOTE_H + ISSUES_H
TONE = {  # text, background
    "ok": LEVEL["완화"][:2],
    "watch": LEVEL["주의"][:2],
    "alarm": LEVEL["위험"][:2],
    "ref": LEVEL["보류"][:2],
    "none": LEVEL["보류"][:2],
}
WIDTH_FULL = 1000  # usable text width of a full-width panel


class TextTooWide(ValueError):
    pass


def _fit(c: Canvas, x, y, s, size, width, **kw) -> None:
    """Draw one line and check its real rendered width."""
    c.text(x, y, s, size, **kw)
    t = c.fig.texts[-1]
    w = t.get_window_extent(c.fig.canvas.get_renderer()).width
    if w > width:
        cut = int(len(s) * width / w)
        raise TextTooWide(f"{len(s)} characters, room for about {cut}: {s}")


def _soxl_panel(c: Canvas, s: dict | None, note: str) -> None:
    c.box(28, 680, 1042, 330 + SOXL_NOTE_H)
    c.text(48, 715, "SOXL 상태", 21, INK, "bold")
    if not s:
        c.text(48, 770, "오늘은 SOXL 브리핑 자료를 받지 못했어.", 16, SUB)
        _fit(c, 48, 810, note, 17, WIDTH_FULL)
        return
    t = s["technical"]
    asof = f"{_md(s['as_of'])} 종가 기준" + ("  (최신 마감보다 늦은 자료)" if s["stale"] else "")
    c.text(1045, 716, asof, 13, RED if s["stale"] else SUB, ha="right")
    rows = s["closes"]
    if len(rows) >= 2:
        ax = c.axes(90, 765, 410, 150)
        ax.fill_between(
            range(len(rows)), [r[2] for r in rows], [r[3] for r in rows], color="#e4ecf7"
        )
        _line(ax, [_md(r[0]) for r in rows], [r[1] for r in rows], BLUE)
        ax.grid(axis="y", color=GRID)
        c.text(90, 748, "파란 선 종가   ·   옅은 띠 E밴드(20일 평균 ±15%)", 12, SUB)
    if t:
        c.text(540, 765, f"${t['close']:,.2f}", 30, INK, "bold")
        chg = t["change_pct_1d"]
        c.text(700, 768, _sign(chg, ".2f") + "%", 18, UP if chg >= 0 else DOWN, "bold")
        lo, up = t["e_lower"], t["e_upper"]
        where = "상단 위" if t["close"] > up else "하단 아래" if t["close"] < lo else "안"
        facts = [
            ("E밴드", f"{lo:.2f} ~ {up:.2f}  ({where})"),
            ("RSI / Signal", f"{t['rsi']:.1f} / {t['rsi_signal']:.1f}"),
            ("스토캐스틱 K / D", f"{t['sto_k']:.1f} / {t['sto_d']:.1f}"),
        ]
    else:
        facts = [("지표", "계산 자료 부족")]
    n = s["next_day"]
    if n["recent"] is not None:
        facts.append(
            (
                "다음 날 ±5% 이상",
                f"최근 3년 {n['recent']}% (상승 {n['recent_up']} · 하락 {n['recent_down']})",
            )
        )
    if s["swing"]["count"] is not None:
        facts.append(("스윙 조건", f"{s['swing']['count']} / 3 충족"))
    for i, (k, v) in enumerate(facts):
        c.text(540, 810 + i * 28, k, 14, SUB)
        c.text(700, 810 + i * 28, v, 14, INK, "bold")
    _fit(c, 48, 958, note, 17, WIDTH_FULL)
    c.text(
        48,
        988,
        "변동 경보 모델은 최종 검증에서 불합격한 연구용이라 참고만 해. "
        "빈도는 과거 통계이고 예측이 아니야.",
        12,
        SUB,
    )
    c.meaning(42, 1004, 1014, 112, explain.soxl(s))


def draw(snap: dict, narr: dict, path) -> None:
    c = Canvas(HEIGHT)
    level = snap["judgment"]["level"]
    s = snap.get("soxl")
    c.header(
        "오늘의 시장 종합 해석",
        f"{_kdate(snap['report_date'])}   /   미국 {_md(snap['session'])} 마감",
    )
    ink, bg, _ = LEVEL.get(level, LEVEL["보류"])
    c.box(28, 138, 1042, 108, bg)
    _fit(
        c, 50, 172, f"{level}  |  {narr['overall_title']}", 25, WIDTH_FULL, color=ink, weight="bold"
    )
    _fit(c, 50, 218, narr["overall_sub"], 17, WIDTH_FULL)

    sig = soxl.signals(level, s)
    for i, x in enumerate(sig):
        left = 28 + i * 263.5
        col, tint = TONE[x["tone"]]
        c.box(left, 263, 252, 137)
        c.box(left + 14, 312, 224, 44, tint, r=8)
        c.text(left + 18, 290, x["name"], 15, SUB, "bold")
        c.text(left + 126, 334, x["value"], 21, col, "bold", ha="center")
        c.text(left + 18, 378, x["detail"], 13, SUB)

    c.box(28, 417, 1042, 246)
    c.text(48, 452, "한 번에 읽으면", 21, INK, "bold")
    c.text(1045, 453, soxl.agreement(sig), 14, SUB, ha="right")
    for i, tag in enumerate(("맞는 점", "엇갈리는 점", "SOXL엔")):
        y = 502 + i * 42
        c.text(48, y, tag, 14, BLUE, "bold")
        _fit(c, 150, y, narr[f"overall_{i + 1}"], 18, 900)
    c.fig.text(fx(48), fy(622), "●", fontsize=8, color=SUB, va="center")
    c.text(66, 622, macro.line(snap["macro"]) or "공식 거시 지표를 받지 못했어.", 14, SUB)

    _soxl_panel(c, s, narr["soxl_note"])

    _SHIFT[0] = SOXL_NOTE_H  # the rows below keep their own coordinates
    c.box(28, 1027, 1042, 176)
    c.text(48, 1062, "SOXL 조사에서 이어 보는 쟁점", 21, INK, "bold")
    rs = snap.get("ecc") or {"error": "missing"}
    if rs.get("error"):
        c.text(48, 1106, "오늘은 ECC 조사 보고서를 받지 못했어.", 15, SUB)
    else:
        asof = f"ECC 보고서 {_md(rs['date'])}판" + ("  (오래된 자료)" if rs["old"] else "")
        c.text(1045, 1063, asof, 13, RED if rs["old"] else SUB, ha="right")
        for i in (1, 2, 3):
            if narr.get(f"issue_{i}"):
                _fit(c, 48, 1072 + i * 34, "•  " + narr[f"issue_{i}"], 17, WIDTH_FULL)

    _SHIFT[0] = SOXL_NOTE_H + ISSUES_H
    c.box(28, 1027, 1042, 176)
    c.text(48, 1062, "AgentNews가 더 알려 준 것", 21, INK, "bold")
    an = snap["agentnews"]
    if an.get("error"):
        for i, ln in enumerate(textwrap.wrap(an["error"], 60)[:2]):
            c.text(48, 1106 + i * 32, ln, 15, SUB)
    else:
        c.text(1045, 1063, "00:00 UTC 판", 13, SUB, ha="right")
        for i in (1, 2, 3):
            if narr.get(f"agent_{i}"):
                _fit(c, 48, 1072 + i * 34, "•  " + narr[f"agent_{i}"], 17, WIDTH_FULL)

    c.box(28, 1220, 1042, 176)
    c.text(48, 1255, "SOXL, 앞으로의 갈림길", 21, INK, "bold")
    c.text(1045, 1256, "조건이 맞을 때의 경로이고 예측이 아니야", 13, SUB, ha="right")
    for i, (tag, key, col) in enumerate(
        (("상방", "path_up", UP), ("중립", "path_mid", "#a87800"), ("하방", "path_down", DOWN))
    ):
        y = 1299 + i * 34
        c.text(48, y, tag, 15, col, "bold")
        _fit(c, 100, y, narr[key], 17, 950)

    c.box(28, 1413, 1042, 170)
    c.text(48, 1447, "이번에 확인할 것", 21, INK, "bold")
    for i in (1, 2, 3):
        if narr.get(f"watch_{i}"):
            _fit(c, 48, 1455 + i * 32, "•  " + narr[f"watch_{i}"], 17, WIDTH_FULL)

    c.footer(
        [
            "자료  SOXL 브리핑(Yahoo Finance) · ECC 조사 보고서 · AgentNews · FRED · 미국 재무부 "
            "· Cboe   /   매매 지시가 아니야"
        ],
        y=1615,
    )
    c.save(path)


def caption(snap: dict, narr: dict) -> str:
    """The message text under the images: the whole reading without opening them."""
    level = snap["judgment"]["level"]
    lines = [f"{level} | {narr['overall_title']}", ""]
    lines += [f"• {narr[f'overall_{i}']}" for i in (1, 2, 3)]
    s = snap.get("soxl")
    t = (s or {}).get("technical")
    if t:
        lines += [
            "",
            f"SOXL ${t['close']:,.2f} ({t['change_pct_1d']:+.2f}%, {_md(s['as_of'])} 종가) · "
            f"변동 경보 {soxl.STAGES.get(s['stage'], soxl.STAGES['ABSTAIN'])[0]}",
        ]
    lines += ["", f"확인할 것: {narr['watch_1']}"]
    if snap["agentnews"].get("url"):
        lines += ["", f"AgentNews 원문: {snap['agentnews']['url']}"]
    return "\n".join(lines)
