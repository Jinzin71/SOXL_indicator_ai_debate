"""The risk-check pages and the judgment-history page, sized to be read on a phone."""

from __future__ import annotations

import datetime as dt

from market_risk import explain, layout
from market_risk import history as hist_mod
from market_risk.layout import (
    ACCENT,
    DOWN,
    GRID,
    INK,
    LINE_A,
    LINE_B,
    SUB,
    UP,
    Badge,
    Card,
    Chart,
    Gap,
    Row,
    Text,
)

LEVEL = {
    "완화": ("#127a4a", "#ddf3e8", "#3cc68a"),
    "주의": ("#8a6200", "#fbf3d6", "#f2c94c"),
    "경계": ("#b35612", "#fbe6d6", "#f2994a"),
    "위험": ("#b02a1c", "#f9dede", "#eb5757"),
    "보류": ("#5d687a", "#eceff3", "#b8c0cc"),
}
LEVELS = ("완화", "주의", "경계", "위험")
ORDER = LEVELS + ("보류",)
WEEKDAY = "월화수목금토일"
DIRECTION_KEY = "▲ 빨강은 오름, ▼ 파랑은 내림 (좋고 나쁨이 아니라 방향)"


def _sign(v: float, fmt: str) -> str:
    return ("+" if v > 0 else "−" if v < 0 else "±") + format(abs(v), fmt)


def _move(v: float, fmt: str, unit: str) -> tuple[str, str]:
    """ "▲ 0.66%" in red, "▼ 0.15%p" in blue."""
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
    ax.plot(range(len(xs)), ys, color=color, lw=3, marker="o", ms=8, zorder=3)
    ticks = range(len(xs)) if every else [0, len(xs) - 1]
    ax.set_xticks(list(ticks))
    ax.set_xticklabels([xs[i] for i in ticks])
    ax.margins(x=0.06, y=0.18)


def meaning(lines: list[str]) -> Card:
    """Tinted strip inside a panel: what the panel's state means, in plain words."""
    body = [Text("무슨 뜻이야?", 30, ACCENT, "bold")] + [Text(s, 30) for s in lines]
    return Card(body, bg="#f3f6fa", pad=22, gap=8)


def _quote(name: str, value: str, chg: float, unit: str, date: str, session: str) -> Card:
    move, col = _move(chg, ".2f", unit)
    stale = date and date != session
    return Card(
        [
            Text(name, 30, SUB, "bold"),
            Text(value, 50, SUB if stale else INK, "bold"),
            Text(move, 34, col, "bold"),
            Badge(f"{_md(date)} 값 · 오늘 아님") if stale else None,
        ]
    )


def _quotes(snap: dict) -> list:
    q, ses = snap["quotes"], snap["session"]
    y10 = q["ust10"]
    cards = [
        _quote("S&P 500", f"{q['spx']['last']:,.2f}", q["spx"]["chg_pct"], "%",
               q["spx"].get("date"), ses),
        _quote("미국 10년물 금리", f"{y10['last']:.2f}%", y10["chg_bp"] / 100, "%p",
               y10.get("date"), ses),
        _quote("나스닥 종합", f"{q['nasdaq']['last']:,.2f}", q["nasdaq"]["chg_pct"], "%",
               q["nasdaq"].get("date"), ses),
        _quote("WTI 유가 (배럴)", f"${q['wti']['last']:,.2f}", q["wti"]["chg_pct"], "%",
               q["wti"].get("date"), ses),
    ]  # fmt: skip
    return [Row(cards[:2]), Row(cards[2:])]


def _credit(snap: dict, narr: dict) -> Card:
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

        body = [
            Text(name, 30, SUB, "bold"),
            Text(f"{ys[-1]:.2f}%", 40, INK, "bold"),
            Text(move, 30, col, "bold"),
            Chart(170, plot, left=80),
        ]
        return Card(body, bg=None, pad=6, gap=2)

    first, last = oas["hy"][0][0], oas["hy"][-1][0]
    return Card(
        [
            Text(f"신용스프레드  {title}", 40, INK, "bold"),
            Text(f"{_md(first)} – {_md(last)} 변화 · 그래프 축은 등급마다 달라", 28, SUB),
            Row([grade("hy", "하이일드 전체"), grade("bb", "BB")]),
            Row([grade("b", "B"), grade("ccc", "CCC 이하")]),
            Text(narr.get("credit_note", ""), 30, SUB),
            meaning(explain.credit(chgs)),
        ],
        gap=12,
    )


def _legend(a: str, b: str) -> Row:
    return Row([Text(f"● {a}", 28, LINE_A, "bold"), Text(f"● {b}", 28, LINE_B, "bold")])


def _vix(snap: dict, narr: dict) -> Card:
    v, vs = snap["vix"], snap["vol_stats"]

    def plot(ax):
        _line(ax, [_md(d) for d, _, _ in v], [s for _, s, _ in v], LINE_A, every=True)
        ax.plot(range(len(v)), [f for _, _, f in v], color=LINE_B, lw=3, marker="o", ms=8)
        ax.grid(axis="y", color=GRID)

    move, _ = _move(vs["vx2_chg_pct"], ".2f", "%")
    return Card(
        [
            Text(narr.get("vix_title") or vs["title"], 40, INK, "bold"),
            _legend(f"현물 {v[-1][1]:.2f}", f"{snap['vx2_label']} {v[-1][2]:.2f}"),
            Chart(300, plot),
            Text(
                f"현물 − {snap['vx2_short']}  {_sign(vs['gap'], '.2f')}p · "
                f"역전 {vs['inversion_days']}일",
                34,
                INK,
                "bold",
            ),
            Text(f"{snap['vx2_short']} 정산가 {move} · 연속 상승 {vs['vx2_up_streak']}일", 28, SUB),
            meaning(explain.vix(vs, snap["vx2_short"])),
        ],
        gap=10,
    )


def _gap_text(prev, now) -> str:
    if prev is None:
        return f"S&P 500 − 기준선  {_sign(now, '.2f')}p"
    return f"전일 {_sign(prev, '.2f')}p  →  {_sign(now, '.2f')}p"


def _level_vs_line(title, line_name, rows, gap_text, footnote, lines) -> Card:
    """S&P 500 (every session) against a reference line (only where it is known)."""

    def plot(ax):
        _line(ax, [_md(d) for d, _, _ in rows], [p for _, p, _ in rows], LINE_A, every=True)
        pts = [(i, f) for i, (_, _, f) in enumerate(rows) if f is not None]
        ax.plot([i for i, _ in pts], [f for _, f in pts], color=LINE_B, lw=3, marker="o", ms=8)
        ax.grid(axis="y", color=GRID)

    return Card(
        [
            Text(title, 40, INK, "bold"),
            _legend("S&P 500", line_name),
            Chart(300, plot, left=100),
            Text(gap_text, 34, INK, "bold"),
            Text(footnote, 28, SUB),
            meaning(lines),
        ],
        gap=10,
    )


def _ma_panel(snap: dict) -> Card:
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


def _gamma_panel(snap: dict, g: dict) -> Card:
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
        f"감마 플립은 {g.get('source') or 'Cboe'} 옵션 미결제약정 기반 추정치",
        explain.gamma(spot, fl, crossed),
    )


def banner(level: str, head: str, lines: list) -> Card:
    ink, bg, _ = LEVEL.get(level, LEVEL["보류"])
    return Card([Text(head, 48, ink, "bold")] + lines, bg=bg, gap=10)


def daily(snap: dict, narr: dict, out_dir, scenario: bool = True) -> list[str]:
    """``scenario=False`` when the integrated card already walks through the next events."""
    lv = snap["judgment"]["level"]
    g = snap.get("gamma") or {}
    news = [Text("간밤 시장을 움직인 뉴스", 40, INK, "bold")]
    news += [Text("•  " + narr[k], 32) for k in ("news_1", "news_2", "news_3") if narr.get(k)]
    sources = (
        "자료  FRED (지수·유가·금리, ICE BofA OAS) · Cboe VIX/VX · "
        + ("미국 재무부 · " if snap["quotes"]["ust10"].get("source") else "")
        + (f"{g.get('source') or 'Cboe'} 옵션 · " if g.get("flip") else "")
        + narr.get("news_sources", "")
    )
    blocks = [
        banner(lv, f"시장 위험  {lv}", [Text(narr["headline"], 36, INK, "bold"),
                                     Text(narr["subline"], 32)]),
        *_quotes(snap),
        Card(news, gap=14),
        _credit(snap, narr),
        _vix(snap, narr),
        _gamma_panel(snap, g) if g.get("flip") else _ma_panel(snap),
        Card(
            [
                Text(narr["scenario_title"], 38, INK, "bold"),
                Text(narr["scenario_line1"], 32),
                Text(narr["scenario_line2"], 30, SUB),
            ],
            gap=10,
        )
        if scenario
        else None,
        Card([Text(DIRECTION_KEY, 26, SUB), Text(sources, 26, SUB)], bg=None, pad=8),
    ]  # fmt: skip
    return layout.render(
        out_dir,
        "daily",
        "위험 점검",
        f"{_kdate(snap['report_date'])} · 미국 {_md(snap['session'])} 마감 · "
        f"신용스프레드 {_md(snap['oas_date'])} 기준",
        blocks,
    )


HISTORY_NOTES = (
    "회색 칸은 보류(자료 부족). 날짜 수는 주말을 포함한 보고일 기준이야.",
    "11/24~12/19 판정은 이전 리포트 이미지에서 옮겨 적었어.",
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
        ax.set_yticklabels(LEVELS, weight="bold")
        for t, lv in zip(ax.get_yticklabels(), LEVELS, strict=True):
            t.set_color(LEVEL[lv][0])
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
                ax.plot(run_x, run_y, color="#9aa7b8", lw=3, zorder=2)
                run_x, run_y = [], []
                ax.axvspan(i - 0.45, i + 0.45, color="#dde3ea", zorder=1)
                continue
            y = LEVELS.index(lv)
            run_x.append(i)
            run_y.append(y)
            ax.scatter([i], [y], s=150, color=LEVEL[lv][0], zorder=3)
        ax.plot(run_x, run_y, color="#9aa7b8", lw=3, zorder=2)

    return plot


def _segment_note(segs: list[dict], i: int) -> str:
    if segs[i]["note"]:
        return segs[i]["note"]
    if i:
        return f"{segs[i - 1]['level']}에서 {segs[i]['level']}로 바뀜"
    return f"{segs[i]['level']} 판정으로 시작"


def history(hist: dict, report_date: str, out_dir, note: str) -> list[str]:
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
        Card(
            [
                Text(lv, 30, LEVEL[lv][0], "bold", ha="center"),
                Text(f"{cnt.get(lv, 0)}일", 36, INK, "bold", ha="center"),
            ],
            pad=12,
            gap=0,
        )
        for lv in ORDER
    ]
    rows = [Text("판정이 바뀐 시점", 40, INK, "bold")]
    for i in range(len(segs) - 1, max(len(segs) - 6, -1), -1):
        sg = segs[i]
        rng = _md(sg["start"])
        if sg["start"] != sg["end"]:
            rng += f" – {_md(sg['end'])}"
        rows += [
            Gap(12),
            Text(f"{rng}   {sg['level']}", 34, LEVEL[sg["level"]][0], "bold"),
            Text(_segment_note(segs, i), 30, SUB),
        ]
    blocks = [
        banner(cur["level"], head, [Text(note, 32)]),
        Card([Text("날짜별 판정 (위로 갈수록 위험)", 36, INK, "bold"),
              Chart(340, _history_chart(shown), left=90, bottom=56)]),
        Row(counts, gap=12),
        Card(rows + [Gap(16)] + [Text(s, 24, SUB) for s in HISTORY_NOTES]),
    ]  # fmt: skip
    return layout.render(
        out_dir,
        "history",
        "판정 이력",
        f"{_md(days[0][0])} – {_md(days[-1][0])} · 판정이 바뀐 날에 보내",
        blocks,
    )
