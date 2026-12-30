"""The integrated reading: a 30-second cover, then the pages that explain it.

Numbers and signal states are drawn from the snapshot by rule; the sentences are Claude's
(narrative.json). A cover sentence that would take too many lines is an error, never clipped.
"""

from __future__ import annotations

import math
import re

from market_risk import explain, heat, layout, macro, soxl
from market_risk.layout import (
    BAND,
    BOLD,
    DOWN,
    GRID,
    HEAVY,
    INK,
    LINE_A,
    SUB,
    UP,
    Badge,
    Chart,
    Gap,
    Gauge,
    LevelScale,
    Row,
    Rule,
    Section,
    Stack,
    Text,
    TextTooWide,
    labelled,
    ruled,
)
from market_risk.render import (
    DIRECTION_KEY,
    LEVEL,
    LEVELS,
    _kdate,
    _line,
    _md,
    _move,
    level_words,
    lines,
    meaning,
)

__all__ = ["TextTooWide", "caption", "draw", "sheets"]

TONE = {  # value colour
    "ok": LEVEL["완화"],
    "watch": LEVEL["주의"],
    "alarm": LEVEL["위험"],
    "ref": INK,
    "none": LEVEL["보류"],
}
PRICE_W = 520
# "12/31 04:00 연준 회의록" -> when, what
WHEN = re.compile(
    r"^(날짜 미정|\d{1,2}/\d{1,2}(?:\([월화수목금토일]\))?(?:\s+\d{1,2}:\d{2})?)\s+(.+)$"
)


def _reading(name: str, value: str, detail: str, color: str) -> Row:
    """One line of the cover's table: what was checked and how, then its state."""
    left = Stack([Text(name, 36, INK, HEAVY), Text(detail, 32, SUB)], gap=0)
    return Row([left, Text(value, 48, color, HEAVY, ha="right")], widths=[0.6, None], middle=True)


def _signal(x: dict) -> Row:
    return _reading(x["name"], x["value"], x["detail"], TONE[x["tone"]])


def _close(s: dict | None, badge: str | None) -> Stack:
    """The day's biggest number."""
    t = (s or {}).get("technical")
    if not t:
        return Stack([Text("SOXL 종가", 36, INK, HEAVY), Text("자료 없음", 80, SUB, HEAVY)])
    move, col = _move(t["change_pct_1d"], ".2f", "%")
    known = t["change_pct_1d"] is not None
    price, size = f"${t['close']:,.2f}", 124
    while layout.text_width(price, size, HEAVY) > PRICE_W:
        size -= 4
    return Stack(
        [
            Text(f"SOXL {_md(s['as_of'])} 종가", 36, INK, HEAVY),
            Row(
                [
                    Text(price, size, INK, HEAVY, lead=1.15),
                    Text(move, 84 if known else 36, col, HEAVY, ha="right", lead=1.15),
                ],
                gap=16,
                widths=[PRICE_W, None],
                middle=True,
            ),
            Badge(badge) if badge else None,
        ],
        gap=0,
    )


def _heat_row(s: dict | None) -> Row:
    """The overheating check in one look: the day's move, then the 5-day average."""
    h = (s or {}).get("heat")
    if not h:
        return _reading("과열 점검", "자료 없음", "가격 자료를 받지 못했어.", SUB)
    day, tag = heat.day_sharp(h), heat.sharp(h)
    value = day or (f"{tag} 상태" if tag else "급등·급락 아님")
    lead = h["day_pct"] if day else h["gap5_pct"]
    color = INK if not (day or tag) else UP if lead >= 0 else DOWN
    word = "높아" if h["gap5_pct"] >= 0 else "낮아"
    detail = f"5일 평균보다 {abs(h['gap5_pct']):.0f}% {word}."
    if day:
        detail = f"{explain.day_move(h)} {detail}"
    elif h["rarer_pct"] is not None:
        detail += f" 지난 1년 중 이보다 더 벌어진 날은 {h['rarer_pct']}%였어."
    return _reading("과열 점검", value, detail, color)


def _watch(narr: dict) -> Section | None:
    """ "<date time> <event> → <how to read it>" as a timetable: the time stands on the left."""
    rows = []
    for i in (1, 2, 3):
        line = narr.get(f"watch_{i}")
        if not line:
            continue
        event, _, reading = line.partition("→")
        m = WHEN.match(event.strip())
        when, what = m.groups() if m else ("", event.strip())
        body = [Text(what, 36, INK, HEAVY, max_lines=2)]
        if reading.strip():
            body.append(Text(reading.strip(), 32, SUB, max_lines=2))
        day, _, hour = when.partition(" ") if ":" in when else (when, "", "")
        time = [Text(day, 36, INK, HEAVY)] + ([Text(hour, 32, SUB)] if hour else [])
        rows.append(Row([Stack(time, 0), Stack(body, 0)], 20, [180, None]) if when
                    else Stack(body, 0))  # fmt: skip
    return Section("확인할 것", ruled(rows, 10), gap=0) if rows else None


def _cover(snap: dict, narr: dict) -> list[layout.Sheet]:
    level = snap["judgment"]["level"]
    s = snap.get("soxl")
    badge = f"{_md(s['as_of'])} 값, 오늘 아님" if s and s["stale"] else None
    sig = soxl.signals(level, s)
    warn = soxl.model_warning(s)
    _, ink, quiet = layout.FIELD.get(level, layout.FIELD["보류"])
    head = Stack(
        [
            Text(f"{_kdate(snap['report_date'])} · 미국 {_md(snap['session'])} 마감", 32, quiet),
            Text(level_words(level), 108, ink, HEAVY, lead=1.3),
            LevelScale(LEVELS, level),
            Gap(24),
            Text(narr["overall_title"], 52, ink, HEAVY, max_lines=2, lead=1.28),
            Text(narr["overall_sub"], 36, ink, max_lines=3),
        ],
        gap=4,
    )
    table = [Rule(space=12)] + ruled([_heat_row(s), _signal(sig[1]), _signal(sig[2])], 10)
    if warn:
        table += [Rule(space=10), Text(warn, 32, LEVEL["주의"], BOLD)]
    blocks = [
        Stack([_close(s, badge)] + table, gap=0),
        _watch(narr),
        Stack(
            [Text("다음 장부터 이유와 지표를 설명해. 매매 지시가 아니야.", 30, SUB),
             Text(DIRECTION_KEY, 30, SUB)],
            gap=0,
        ),
    ]  # fmt: skip
    out = layout.plan("integrated", "", "", blocks, level, head)
    if len(out) > 1:
        raise TextTooWide("the cover runs onto a second image: shorten overall_* and watch_*")
    return out


def _gauge(name: str, gap: float, limit: float, last: bool, tag: str | None = None) -> Stack:
    word, color = ("높음", UP) if gap >= 0 else ("낮음", DOWN)
    left = [Text(name, 34, INK, BOLD)] + ([Text(tag, 32, color, HEAVY)] if tag else [])
    value = Text(f"{abs(gap):.0f}% {word}", 56, color, HEAVY, ha="right")
    row = Row([Stack(left, 0), value], widths=[0.58, None], middle=True)
    return Stack([row, Gauge(gap, limit, last)], gap=6)


def _summary(h: dict | None, x: dict | None) -> list[str]:
    parts = []
    if h:
        tag = heat.sharp(h)
        move = {"단기 급등": "많이 올랐어", "단기 급락": "많이 내렸어"}.get(tag)
        day = {"하루 급등": "크게 올랐어", "하루 급락": "크게 내렸어"}.get(heat.day_sharp(h))
        if day:
            parts.append(f"하루 만에 {day}.")
        short = "5일 평균으로는" if day else "짧게는"
        parts.append(f"{short} {move}." if move else f"{short} 평소 범위에 가까워.")
    if x:
        side = "위야" if x["gap_pct"] >= 0 else "아래야"
        parts.append(f"긴 흐름(SOXX 200일)으로는 평균 {side}.")
    return parts


def _heat_page(snap: dict) -> list[layout.Sheet]:
    s = snap.get("soxl") or {}
    h, x = s.get("heat"), s.get("soxx")
    if not h and not x:
        return []
    found = []
    if h:
        found += [("SOXL, 최근 5일 평균보다", h["gap5_pct"], heat.sharp(h)),
                  ("SOXL, 최근 20일 평균보다", h["gap20_pct"], None)]  # fmt: skip
    if x:
        found.append(("SOXX(1배 반도체), 200일 평균보다", x["gap_pct"], None))
    # one scale for all bars, so their lengths can be compared
    limit = max(Gauge(0).limit, math.ceil(max(abs(g) for _, g, _ in found) / 10) * 10)
    bars = [_gauge(n, g, limit, i == len(found) - 1, tag) for i, (n, g, tag) in enumerate(found)]
    level = snap["judgment"]["level"]
    stale = " (최신 마감보다 늦은 자료)" if s.get("stale") else ""
    return layout.plan(
        "heat",
        "과열 점검",
        f"평균보다 얼마나 떨어져 있나 · {_md(s['as_of'])} 종가{stale}",
        [
            Stack([Text(line, 46, INK, HEAVY, lead=1.3) for line in _summary(h, x)]),
            Section("평균과의 거리", bars, gap=30),
            Section("지난 1년과 비교하면", lines(explain.heat(h)), gap=0) if h else None,
        ],
        level,
        tag=level_words(level),
    )


def _soxl_card(s: dict | None, note: str) -> Section:
    if not s:
        return Section("SOXL 지표", [Text("오늘은 SOXL 자료를 받지 못했어.", 34), Text(note, 34)])
    t, rows = s["technical"], s["closes"]
    stale = " (최신 마감보다 늦은 자료)" if s["stale"] else ""
    body = []

    def plot(ax):
        ax.fill_between(range(len(rows)), [r[2] for r in rows], [r[3] for r in rows], color=BAND)
        _line(ax, [_md(r[0]) for r in rows], [r[1] for r in rows], LINE_A)
        ax.grid(axis="y", color=GRID)

    if len(rows) >= 2:
        body += [Text("선은 종가, 회색 띠는 E밴드(20일 평균 ±15%)", 30, SUB), Chart(330, plot)]
    if t:
        lo, up = t["e_lower"], t["e_upper"]
        where = "상단 위" if t["close"] > up else "하단 아래" if t["close"] < lo else "안"
        facts = [
            ("E밴드", f"{lo:.2f} ~ {up:.2f} ({where})"),
            ("RSI / Signal", f"{t['rsi']:.1f} / {t['rsi_signal']:.1f}"),
            ("스토캐스틱 K / D", f"{t['sto_k']:.1f} / {t['sto_d']:.1f}"),
        ]
    else:
        facts = [("지표", "계산 자료 부족")]
    n = s["next_day"]
    if n["recent"] is not None:
        facts.append(("±5% 넘긴 날", f"상승 {n['recent_up']}%, 하락 {n['recent_down']}%"))
    if s["ma20"].get("direction"):
        facts.append(("20일선 방향", s["ma20"]["direction"]))
    if s["swing"]["count"] is not None:
        facts.append(("스윙 조건", f"{s['swing']['count']} / 3 충족"))
    body += [Text(note, 34), Rule(space=6)]
    body += ruled([Row([Text(k, 34), Text(v, 34, INK, HEAVY, ha="right")]) for k, v in facts], 0)
    body += [
        Text("빈도는 과거 통계이고 예측이 아니야.", 30, SUB),
        meaning(explain.soxl(s)),
    ]
    return Section("SOXL 지표", body, gap=6, note=f"{_md(s['as_of'])} 종가 기준{stale}")


def _facts(title: str, asof: str, items: list[str]) -> Section:
    return Section(title, lines(items), gap=0, note=asof or None)


def _issues(snap: dict, narr: dict) -> tuple[Section, Section | None]:
    """The open questions with the day they were renewed, and the day's deep look if any."""
    title = "SOXL 조사에서 이어 보는 쟁점"
    items = [narr[f"issue_{i}"] for i in (1, 2, 3) if narr.get(f"issue_{i}")]
    saved, rs = snap.get("issues"), snap.get("ecc") or {"error": "missing"}
    if saved:
        late = saved["date"] != snap["report_date"]
        asof = f"{_md(saved['date'])} 갱신" + (" (오늘은 갱신하지 못했어)" if late else "")
        card = _facts(title, asof, items)
    elif rs.get("error"):
        card = _facts(title, "", ["오늘은 지난 조사 자료를 받지 못했어."])
    else:
        old = " (오래된 자료)" if rs["old"] else ""
        card = _facts(title, f"{_md(rs['date'])} 조사 기준{old}", items)
    topic = ((saved or {}).get("deep") or {}).get("topic")
    if not topic:
        return card, None
    return card, _facts("오늘 깊게 본 쟁점", topic, [narr[f"deep_{i}"] for i in (1, 2, 3)])


def _details(snap: dict, narr: dict) -> list[layout.Sheet]:
    s = snap.get("soxl")
    level = snap["judgment"]["level"]
    sig = soxl.signals(level, s)
    together = [
        labelled(tag, narr[f"overall_{i + 1}"])
        for i, tag in enumerate(("맞는 점", "엇갈리는 점", "SOXL엔"))
    ]
    numbers = macro.line(snap["macro"]) or "공식 거시 지표를 받지 못했어."
    together.append(labelled("숫자", Text(numbers, 32, SUB)))
    paths = [
        labelled(tag, narr[key], col)
        for tag, key, col in (
            ("▲ 상방", "path_up", UP),
            ("● 중립", "path_mid", SUB),
            ("▼ 하방", "path_down", DOWN),
        )
    ]
    issues, deep = _issues(snap, narr)
    an = snap["agentnews"]
    if an.get("error"):
        more = ["오늘은 추가 뉴스를 받지 못했어."]
    else:
        more = [narr[f"agent_{i}"] for i in (1, 2, 3) if narr.get(f"agent_{i}")]
    blocks = [
        Section("한 번에 읽으면", ruled(together, 12), gap=0, note=soxl.agreement(sig)),
        Section(
            "SOXL, 앞으로의 갈림길",
            ruled(paths, 12),
            gap=0,
            note="조건이 맞을 때의 경로이고 예측이 아니야.",
        ),
        deep,
        _soxl_card(s, narr["soxl_note"]),
        issues,
        _facts("더 알아둘 것", "", more),
    ]
    return layout.plan(
        "detail",
        "해설",
        f"{_kdate(snap['report_date'])} · SOXL과 시장을 함께 본 것",
        blocks,
        level,
        tag=level_words(level),
    )


def sheets(snap: dict, narr: dict) -> list[layout.Sheet]:
    """The cover, then the explanation pages."""
    return _cover(snap, narr) + _heat_page(snap) + _details(snap, narr)


def draw(snap: dict, narr: dict, out_dir) -> list[str]:
    return layout.write(out_dir, sheets(snap, narr))


def caption(snap: dict, narr: dict) -> str:
    """The message text under the images: the whole reading without opening them."""
    level = snap["judgment"]["level"]
    lines = [f"{level} | {narr['overall_title']}", ""]
    lines += [f"• {narr[f'overall_{i}']}" for i in (1, 2, 3)]
    s = snap.get("soxl")
    t = (s or {}).get("technical")
    if t:
        move, _ = _move(t["change_pct_1d"], ".2f", "%")
        recent = s["next_day"]["recent"]
        lines += [
            "",
            f"SOXL ${t['close']:,.2f} ({move}, {_md(s['as_of'])} 종가)"
            + (f" · 다음 날 ±5% 이상 {recent}%" if recent is not None else ""),
        ]
        if soxl.model_warning(s):
            lines.append(soxl.model_warning(s))
    lines += ["", f"확인할 것: {narr['watch_1']}"]
    return "\n".join(lines)
