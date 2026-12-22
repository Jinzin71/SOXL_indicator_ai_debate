"""The integrated reading: a 30-second cover, then the pages that explain it.

Numbers and signal states are drawn from the snapshot by rule; the sentences are Claude's
(narrative.json). A cover sentence that would take too many lines is an error, never clipped.
"""

from __future__ import annotations

from market_risk import explain, heat, layout, macro, soxl
from market_risk.layout import (
    ACCENT,
    DOWN,
    GRID,
    INK,
    LINE_A,
    SUB,
    UP,
    Badge,
    Card,
    Chart,
    Gap,
    Row,
    Text,
    TextTooWide,
)
from market_risk.render import (
    DIRECTION_KEY,
    LEVEL,
    _kdate,
    _line,
    _md,
    _move,
    banner,
    meaning,
)

__all__ = ["TextTooWide", "caption", "draw"]

TONE = {  # value colour
    "ok": LEVEL["완화"][0],
    "watch": LEVEL["주의"][0],
    "alarm": LEVEL["위험"][0],
    "ref": INK,
    "none": LEVEL["보류"][0],
}


def _tile(name: str, value: str, detail: str, color: str, badge: str | None = None) -> Card:
    return Card(
        [
            Text(name, 30, SUB, "bold"),
            Text(value, 54, color, "bold"),
            Text(detail, 28, SUB),
            Badge(badge) if badge else None,
        ]
    )


def _signal_tile(x: dict, badge: str | None) -> Card:
    value, color = x["value"], TONE[x["tone"]]
    if x["name"] == "SOXL 20일선":  # a price direction, so it follows the up / down colours
        for word, arrow, c in (("상승", "▲", UP), ("하락", "▼", DOWN)):
            if value.startswith(word):
                value, color = f"{arrow} {value}", c
    return _tile(x["name"], value, x["detail"], color, badge)


def _close_tile(s: dict | None, badge: str | None) -> Card:
    t = (s or {}).get("technical")
    if not t:
        return _tile("SOXL 종가", "자료 없음", "SOXL 브리핑 누락", SUB)
    move, col = _move(t["change_pct_1d"], ".2f", "%")
    return _tile(f"SOXL {_md(s['as_of'])} 종가", f"${t['close']:,.2f}", move, col, badge)


def _watch(narr: dict) -> Card | None:
    """ "<date time> <event> → <how to read it>" lines, the reading set small under the event."""
    body = [Text("확인할 것", 40, INK, "bold")]
    for i in (1, 2, 3):
        line = narr.get(f"watch_{i}")
        if not line:
            continue
        event, _, reading = line.partition("→")
        body += [Gap(8), Text(event.strip(), 34, INK, "bold", max_lines=2)]
        if reading.strip():
            body.append(Text(reading.strip(), 30, SUB, max_lines=2))
    return Card(body, gap=2) if len(body) > 1 else None


def _cover(snap: dict, narr: dict, out_dir) -> list[str]:
    level = snap["judgment"]["level"]
    s = snap.get("soxl")
    badge = f"{_md(s['as_of'])} 값 · 오늘 아님" if s and s["stale"] else None
    sig = soxl.signals(level, s)
    warn = soxl.model_warning(s)
    blocks = [
        banner(
            level,
            f"시장 위험  {level}",
            [
                Text(narr["overall_title"], 40, INK, "bold", max_lines=2),
                Text(narr["overall_sub"], 34, max_lines=3),
            ],
        ),
        Row([_close_tile(s, badge), _signal_tile(sig[1], badge)]),
        Row([_signal_tile(sig[2], badge), _signal_tile(sig[3], badge)]),
        Card([Text(warn, 30, LEVEL["주의"][0], "bold")], bg=LEVEL["주의"][1]) if warn else None,
        _watch(narr),
        Card(
            [Text("다음 장부터 이유와 지표를 설명해. 매매 지시가 아니야.", 26, SUB),
             Text(DIRECTION_KEY, 26, SUB)],
            bg=None,
            pad=8,
        ),
    ]  # fmt: skip
    names = layout.render(
        out_dir,
        "integrated",
        "오늘의 시장",
        f"{_kdate(snap['report_date'])} · 미국 {_md(snap['session'])} 마감",
        blocks,
    )
    if len(names) > 1:
        raise TextTooWide("the cover runs onto a second image: shorten overall_* and watch_*")
    return names


def _gap_row(name: str, gap: float, tag: str | None = None) -> Row:
    word, color = ("높음", UP) if gap >= 0 else ("낮음", DOWN)
    value = f"{abs(gap):.0f}% {word}" + (f" ({tag})" if tag else "")
    return Row([Text(name, 30, SUB), Text(value, 30, color, "bold", ha="right")])


def _heat_block(s: dict) -> list:
    h, x = s.get("heat"), s.get("soxx")
    if not h and not x:
        return []
    out = [Gap(14), Text("과열 점검", 34, INK, "bold")]
    if h:
        out.append(_gap_row("SOXL 5일 평균보다", h["gap5_pct"], heat.sharp(h)))
        out.append(_gap_row("SOXL 20일 평균보다", h["gap20_pct"]))
    if x:
        out.append(_gap_row("SOXX 200일 평균보다", x["gap_pct"]))
        out.append(
            Text(f"SOXX는 반도체 지수를 1배로 따라가는 ETF야. 종가 ${x['close']:,.2f}", 26, SUB)
        )
    return out + ([Text(line, 30) for line in explain.heat(h)] if h else [])


def _soxl_card(s: dict | None, note: str) -> Card:
    head = [Text("SOXL 지표", 40, INK, "bold")]
    if not s:
        return Card(head + [Text("오늘은 SOXL 브리핑 자료를 받지 못했어.", 30, SUB),
                            Text(note, 32)])  # fmt: skip
    t, rows = s["technical"], s["closes"]
    stale = "  (최신 마감보다 늦은 자료)" if s["stale"] else ""
    body = head + [Text(f"{_md(s['as_of'])} 종가 기준{stale}", 28, SUB)]

    def plot(ax):
        ax.fill_between(
            range(len(rows)), [r[2] for r in rows], [r[3] for r in rows], color="#dbe6f5"
        )
        _line(ax, [_md(r[0]) for r in rows], [r[1] for r in rows], LINE_A)
        ax.grid(axis="y", color=GRID)

    if len(rows) >= 2:
        body += [Text("선은 종가, 옅은 띠는 E밴드(20일 평균 ±15%)", 26, SUB), Chart(330, plot)]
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
        facts.append(("±5% 넘긴 날", f"상승 {n['recent_up']}% · 하락 {n['recent_down']}%"))
    if s["swing"]["count"] is not None:
        facts.append(("스윙 조건", f"{s['swing']['count']} / 3 충족"))
    body += [Row([Text(k, 30, SUB), Text(v, 30, INK, "bold", ha="right")]) for k, v in facts]
    body += _heat_block(s)
    body += [
        Gap(6),
        Text(note, 32),
        Text("빈도는 과거 통계이고 예측이 아니야.", 26, SUB),
        meaning(explain.soxl(s)),
    ]
    return Card(body, gap=10)


def _bullets(title: str, asof: str, lines: list[str], old: bool = False) -> Card:
    body = [Text(title, 40, INK, "bold")]
    if asof:
        body.append(Text(asof, 26, LEVEL["위험"][0] if old else SUB))
    return Card(body + [Text("•  " + x, 32) for x in lines], gap=12)


def _details(snap: dict, narr: dict, out_dir) -> list[str]:
    s = snap.get("soxl")
    sig = soxl.signals(snap["judgment"]["level"], s)
    together = [Text("한 번에 읽으면", 40, INK, "bold"), Text(soxl.agreement(sig), 28, SUB)]
    for i, tag in enumerate(("맞는 점", "엇갈리는 점", "SOXL엔")):
        together += [Gap(8), Text(tag, 30, ACCENT, "bold"), Text(narr[f"overall_{i + 1}"], 32)]
    together += [
        Gap(8),
        Text(macro.line(snap["macro"]) or "공식 거시 지표를 받지 못했어.", 26, SUB),
    ]

    paths = [
        Text("SOXL, 앞으로의 갈림길", 40, INK, "bold"),
        Text("조건이 맞을 때의 경로이고 예측이 아니야", 26, SUB),
    ]
    for tag, key, col in (
        ("▲ 상방", "path_up", UP),
        ("● 중립", "path_mid", SUB),
        ("▼ 하방", "path_down", DOWN),
    ):
        paths += [Gap(8), Text(tag, 30, col, "bold"), Text(narr[key], 32)]

    rs = snap.get("ecc") or {"error": "missing"}
    if rs.get("error"):
        issues = _bullets(
            "SOXL 조사에서 이어 보는 쟁점", "", ["오늘은 ECC 조사 보고서를 받지 못했어."]
        )
    else:
        issues = _bullets(
            "SOXL 조사에서 이어 보는 쟁점",
            f"ECC 보고서 {_md(rs['date'])}판" + ("  (오래된 자료)" if rs["old"] else ""),
            [narr[f"issue_{i}"] for i in (1, 2, 3) if narr.get(f"issue_{i}")],
            rs["old"],
        )
    an = snap["agentnews"]
    if an.get("error"):
        agent = _bullets("AgentNews가 더 알려 준 것", "", [an["error"]])
    else:
        agent = _bullets(
            "AgentNews가 더 알려 준 것",
            "00:00 UTC 판",
            [narr[f"agent_{i}"] for i in (1, 2, 3) if narr.get(f"agent_{i}")],
        )
    blocks = [
        Card(together, gap=4),
        Card(paths, gap=4),
        _soxl_card(s, narr["soxl_note"]),
        issues,
        agent,
        Card(
            [Text("자료  SOXL 브리핑(Yahoo Finance) · ECC 조사 보고서 · AgentNews · FRED · "
                  "미국 재무부 · Cboe", 26, SUB)],
            bg=None,
            pad=8,
        ),
    ]  # fmt: skip
    return layout.render(
        out_dir,
        "detail",
        "해설",
        f"{_kdate(snap['report_date'])} · SOXL과 시장을 함께 본 것",
        blocks,
    )


def draw(snap: dict, narr: dict, out_dir) -> tuple[list[str], list[str]]:
    """File names of the cover and of the explanation pages."""
    return _cover(snap, narr, out_dir), _details(snap, narr, out_dir)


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
    if snap["agentnews"].get("url"):
        lines += ["", f"AgentNews 원문: {snap['agentnews']['url']}"]
    return "\n".join(lines)
