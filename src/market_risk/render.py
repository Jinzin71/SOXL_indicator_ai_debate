"""The risk-check pages and the judgment-history page, sized to be read on a phone."""

from __future__ import annotations

import datetime as dt

from market_risk import explain, layout
from market_risk import history as hist_mod
from market_risk.layout import (
    BOLD,
    DOWN,
    GRID,
    HEAVY,
    INK,
    LINE_A,
    LINE_B,
    SUB,
    UP,
    Badge,
    Chart,
    Gap,
    Row,
    Rule,
    Section,
    Stack,
    Text,
    labelled,
    ruled,
)

LEVEL = {  # each level's colour as text or a mark on the white page
    "완화": "#0d6b42",
    "주의": "#856000",
    "경계": "#b0500c",
    "위험": "#9c1f17",
    "보류": "#5b6575",
}
LEVELS = ("완화", "주의", "경계", "위험")
ORDER = LEVELS + ("보류",)
WEEKDAY = "월화수목금토일"
DIRECTION_KEY = "▲ 빨강은 오름, ▼ 파랑은 내림. 좋고 나쁨이 아니라 방향이야."


def level_words(level: str) -> str:
    return "시장이 위험해" if level == "위험" else f"시장 위험 {level}"


def _sign(v: float, fmt: str) -> str:
    return ("+" if v > 0 else "−" if v < 0 else "±") + format(abs(v), fmt)


def _move(v: float | None, fmt: str, unit: str) -> tuple[str, str]:
    """ "▲ 0.66%" in red, "▼ 0.15%p" in blue."""
    if v is None:  # the SOXL briefing had no row for the session before
        return "전일 대비 확인 불가", SUB
    body = format(abs(v), fmt) + unit
    if float(format(abs(v), fmt)) == 0:
        return f"보합 {body}", SUB
    return (f"▲ {body}", UP) if v > 0 else (f"▼ {body}", DOWN)


def _md(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x.month}/{x.day}"


def _kdate(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x.month}.{x.day} {WEEKDAY[x.weekday()]}"


def _line(ax, xs, ys, color, every=False):
    ax.plot(range(len(xs)), ys, color=color, lw=4, marker="o", ms=9, zorder=3)
    ticks = range(len(xs)) if every else [0, len(xs) - 1]
    ax.set_xticks(list(ticks))
    ax.set_xticklabels([xs[i] for i in ticks])
    ax.margins(x=0.06, y=0.18)


def meaning(lines: list[str]) -> Stack:
    """Closing part of a section: what the section's state means, in plain words."""
    body = [Rule(space=16), Text("무슨 뜻이야?", 36, INK, HEAVY)] + [Text(s, 34) for s in lines]
    return Stack(body, gap=8)


def _quote(name: str, value: str, chg: float, unit: str, date: str, session: str) -> Row:
    move, col = _move(chg, ".2f", unit)
    stale = date and date < session
    ahead = date and date > session  # WTI can be a day past the index session
    label = Stack(
        [
            Text(name, 34, INK, BOLD),
            Badge(f"{_md(date)} 값, 오늘 아님") if stale else None,
            Badge(f"{_md(date)} 값") if ahead else None,
        ]
    )
    return Row(
        [
            label,
            Text(value, 48, SUB if stale else INK, HEAVY, ha="right"),
            Text(move, 38, col, HEAVY, ha="right"),
        ],
        gap=16,
        widths=[None, 280, 240],
        middle=True,
    )


def _quotes(snap: dict) -> Section:
    q, ses = snap["quotes"], snap["session"]
    y10 = q["ust10"]
    rows = [
        _quote("S&P 500", f"{q['spx']['last']:,.2f}", q["spx"]["chg_pct"], "%",
               q["spx"].get("date"), ses),
        _quote("나스닥 종합", f"{q['nasdaq']['last']:,.2f}", q["nasdaq"]["chg_pct"], "%",
               q["nasdaq"].get("date"), ses),
        _quote("미국 10년물 금리", f"{y10['last']:.2f}%", y10["chg_bp"] / 100, "%p",
               y10.get("date"), ses),
        _quote("WTI 유가 (배럴)", f"${q['wti']['last']:,.2f}", q["wti"]["chg_pct"], "%",
               q["wti"].get("date"), ses),
    ]  # fmt: skip
    return Section("지수와 금리, 유가", ruled(rows, 8), gap=0, note=DIRECTION_KEY)


def _credit(snap: dict, narr: dict) -> Section:
    oas = snap["oas"]
    chgs = {k: round((v[-1][1] - v[0][1]) * 100) for k, v in oas.items()}
    if all(v < 0 for v in chgs.values()):
        title = "전 등급 축소"
    elif all(v > 0 for v in chgs.values()):
        title = "전 등급 확대"
    else:
        title = "등급별 혼조"

    def grade(key, name):
        series = oas[key]
        ys = [v for _, v in series]
        move, col = _move(chgs[key] / 100, ".2f", "%p")

        def plot(ax):
            _line(ax, [_md(d) for d, _ in series], ys, LINE_A)
            ax.set_yticks([min(ys), max(ys)])
            ax.set_yticklabels([f"{min(ys):.2f}", f"{max(ys):.2f}"])
            ax.grid(axis="y", color=GRID)

        now = Row(
            [Text(f"{ys[-1]:.2f}%", 46, INK, HEAVY), Text(move, 34, col, HEAVY, ha="right")],
            middle=True,
        )
        return Stack([Text(name, 34, INK, BOLD), now, Chart(170, plot, left=84)], gap=0)

    first, last = oas["hy"][0][0], oas["hy"][-1][0]
    return Section(
        f"신용스프레드 {title}",
        [
            Row([grade("hy", "하이일드 전체"), grade("bb", "BB")], gap=56),
            Gap(8),
            Row([grade("b", "B"), grade("ccc", "CCC 이하")], gap=56),
            Text(narr.get("credit_note", ""), 34),
            meaning(explain.credit(chgs)),
        ],
        note=f"{_md(first)} – {_md(last)} 변화. 그래프 축은 등급마다 달라.",
    )


def _legend(a: str, b: str) -> Row:
    return Row([Text(f"● {a}", 32, LINE_A, BOLD), Text(f"● {b}", 32, LINE_B, BOLD)])


def _vix(snap: dict, narr: dict) -> Section:
    v, vs = snap["vix"], snap["vol_stats"]

    def plot(ax):
        _line(ax, [_md(d) for d, _, _ in v], [s for _, s, _ in v], LINE_A, every=True)
        ax.plot(range(len(v)), [f for _, _, f in v], color=LINE_B, lw=4, marker="o", ms=9)
        ax.grid(axis="y", color=GRID)

    move, _ = _move(vs["vx2_chg_pct"], ".2f", "%")
    return Section(
        narr.get("vix_title") or vs["title"],
        [
            _legend(f"현물 {v[-1][1]:.2f}", f"{snap['vx2_label']} {v[-1][2]:.2f}"),
            Chart(280, plot),
            Text(
                f"현물 − {snap['vx2_short']}  {_sign(vs['gap'], '.2f')}p, "
                f"역전 {vs['inversion_days']}일",
                38,
                INK,
                HEAVY,
            ),
            Text(f"{snap['vx2_short']} 정산가 {move}, 연속 상승 {vs['vx2_up_streak']}일", 30, SUB),
            meaning(explain.vix(vs, snap["vx2_short"])),
        ],
    )


def _gap_text(prev, now) -> str:
    if prev is None:
        return f"S&P 500 − 기준선  {_sign(now, '.2f')}p"
    return f"전일 {_sign(prev, '.2f')}p  →  {_sign(now, '.2f')}p"


def _level_vs_line(title, line_name, rows, gap_text, footnote, lines) -> Section:
    """S&P 500 (every session) against a reference line (only where it is known)."""

    def plot(ax):
        _line(ax, [_md(d) for d, _, _ in rows], [p for _, p, _ in rows], LINE_A, every=True)
        pts = [(i, f) for i, (_, _, f) in enumerate(rows) if f is not None]
        ax.plot([i for i, _ in pts], [f for _, f in pts], color=LINE_B, lw=4, marker="o", ms=9)
        ax.grid(axis="y", color=GRID)

    return Section(
        title,
        [
            _legend("S&P 500", line_name),
            Chart(280, plot, left=100),
            Text(gap_text, 38, INK, HEAVY),
            Text(footnote, 30, SUB),
            meaning(lines),
        ],
    )


def _ma_panel(snap: dict) -> Section:
    """S&P 500 vs its 50-day average (used when the gamma flip estimate is unavailable)."""
    s = snap["spx_ma"]
    above = s[-1][1] >= s[-1][2]
    return _level_vs_line(
        f"S&P 500, 50일선 {'위' if above else '아래'}",
        f"50일 평균 {s[-1][2]:,.2f}",
        s,
        _gap_text(s[-2][1] - s[-2][2], s[-1][1] - s[-1][2]),
        "감마 플립 추정 실패로 50일 이동평균으로 대체",
        explain.moving_average(above),
    )


def _gamma_panel(snap: dict, g: dict) -> Section:
    """S&P 500 vs the estimated gamma flip (flip points only on days it was recorded)."""
    rows = list(snap.get("gamma_series") or [])
    if not rows or rows[-1][0] != snap["session"]:
        rows.append((snap["session"], g["spot"], g["flip"]))
    else:
        rows[-1] = (rows[-1][0], rows[-1][1], g["flip"])
    rows = rows[-5:]
    spot, fl = rows[-1][1], rows[-1][2]
    prev = next(((p - f) for _, p, f in reversed(rows[:-1]) if f is not None), None)
    above = spot >= fl
    crossed = prev is not None and (prev < 0) != (spot - fl < 0)
    word = ("상향 돌파" if above else "하향 이탈") if crossed else ("위" if above else "아래")
    return _level_vs_line(
        f"S&P 500, 감마 플립 {word}",
        f"감마 플립 {fl:,.2f}",
        rows,
        _gap_text(prev, spot - fl),
        "감마 플립은 옵션 미결제약정 기반 추정치",
        explain.gamma(spot, fl, crossed),
    )


def lines(items: list[str]) -> list:
    """Separate facts, one under the other, told apart by hairlines instead of bullets."""
    return ruled([Text(x, 34) for x in items], 12)


def daily(snap: dict, narr: dict, scenario: bool = True) -> list[layout.Sheet]:
    """``scenario=False`` when the integrated card already walks through the next events."""
    lv = snap["judgment"]["level"]
    g = snap.get("gamma") or {}
    news = [narr[k] for k in ("news_1", "news_2", "news_3") if narr.get(k)]
    blocks = [
        Stack([Text(narr["headline"], 52, INK, HEAVY, lead=1.28), Text(narr["subline"], 34)], 10),
        _quotes(snap),
        Section("간밤 시장을 움직인 뉴스", lines(news), gap=0),
        _credit(snap, narr),
        _vix(snap, narr),
        _gamma_panel(snap, g) if g.get("flip") else _ma_panel(snap),
        Section(
            narr["scenario_title"],
            [Text(narr["scenario_line1"], 34), Text(narr["scenario_line2"], 32, SUB)],
        )
        if scenario
        else None,
    ]
    return layout.plan(
        "daily",
        "위험 점검",
        f"{_kdate(snap['report_date'])} · 미국 {_md(snap['session'])} 마감 · "
        f"신용스프레드 {_md(snap['oas_date'])} 기준",
        blocks,
        lv,
        tag=level_words(lv),
    )


HISTORY_NOTES = (
    "회색 칸은 자료가 부족해 판정을 보류한 날이야. 날짜 수는 보고일 기준이고 주말도 들어가.",
    "'완화'는 위험이 줄었다는 뜻이고, 안전을 보장하지 않아.",
)


def level_changed(hist: dict) -> bool:
    """Whether the newest report's level differs from the one before it."""
    levels = [lv for _, lv in sorted(hist["days"].items())]
    return len(levels) < 2 or levels[-1] != levels[-2]


def _history_chart(shown):
    def plot(ax):
        ax.set_ylim(-0.4, 3.4)
        ax.set_xlim(-0.6, len(shown) - 0.4)
        ax.set_yticks(range(4))
        ax.set_yticklabels(LEVELS, weight=BOLD)
        for t, lv in zip(ax.get_yticklabels(), LEVELS, strict=True):
            t.set_color(LEVEL[lv])
        ax.grid(axis="y", color=GRID)
        days = [dt.date.fromisoformat(d) for d, _ in shown]
        ticks, labels = [], []
        last = -10
        for i, d in enumerate(days):
            new_month = i == 0 or d.month != days[i - 1].month
            if new_month or (i - last >= 4 and all(x.month == d.month for x in days[i : i + 3])):
                ticks.append(i)
                labels.append(f"{d.month}/{d.day}")
                last = i
        ax.set_xticks(ticks)
        ax.set_xticklabels(labels)
        run_x, run_y = [], []
        for i, (_, lv) in enumerate(shown):
            if lv == "보류":
                ax.plot(run_x, run_y, color="#a9b2bd", lw=4, zorder=2)
                run_x, run_y = [], []
                ax.axvspan(i - 0.45, i + 0.45, color=layout.BAND, zorder=1)
                continue
            y = LEVELS.index(lv)
            run_x.append(i)
            run_y.append(y)
            ax.scatter([i], [y], s=190, color=LEVEL[lv], zorder=3)
        ax.plot(run_x, run_y, color="#a9b2bd", lw=4, zorder=2)

    return plot


def _segment_note(segs: list[dict], i: int) -> str:
    if segs[i]["note"]:
        return segs[i]["note"]
    if i:
        return f"{segs[i - 1]['level']}에서 {segs[i]['level']}로 바뀜"
    return f"{segs[i]['level']} 판정으로 시작"


def history(hist: dict, report_date: str, note: str) -> list[layout.Sheet]:
    days = sorted(hist["days"].items())
    segs = hist_mod.segments(hist)
    cur = segs[-1]
    if len(segs) >= 2:
        prev = segs[-2]
        head = f"{_md(prev['end'])} {prev['level']} → {_md(cur['start'])} {cur['level']}"
    else:
        head = f"{cur['level']} 유지"
    shown = days[-30:]
    cnt = hist_mod.counts({"days": dict(shown)})
    counts = [
        Stack(
            [
                Text(lv, 32, LEVEL[lv], HEAVY, ha="center"),
                Text(f"{cnt.get(lv, 0)}일", 42, INK, HEAVY, ha="center"),
            ],
            gap=0,
        )
        for lv in ORDER
    ]
    rows = []
    for i in range(len(segs) - 1, max(len(segs) - 6, -1), -1):
        sg = segs[i]
        rng = _md(sg["start"])
        if sg["start"] != sg["end"]:
            rng += f" – {_md(sg['end'])}"
        body = Stack([Text(sg["level"], 38, LEVEL[sg["level"]], HEAVY),
                      Text(_segment_note(segs, i), 32)], gap=0)  # fmt: skip
        rows.append(labelled(rng, body, width=250))
    blocks = [
        Stack([Text(head, 52, INK, HEAVY, lead=1.28), Text(note, 34)], 10),
        Section(
            "날짜별 판정",
            [Chart(340, _history_chart(shown), left=90, bottom=56), Gap(6), Row(counts, gap=12)],
            note="위로 갈수록 위험해.",
        ),
        Section("판정이 바뀐 시점", ruled(rows, 10), gap=0),
        Stack([Text(s, 30, SUB) for s in HISTORY_NOTES]),
    ]
    return layout.plan(
        "history",
        "판정 이력",
        f"{_md(days[0][0])} – {_md(days[-1][0])} · 판정이 바뀐 날에 보내",
        blocks,
        cur["level"],
        tag=level_words(cur["level"]),
    )
