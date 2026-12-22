"""Two report images (1100 x 1300 layout, saved at 2x): the daily check and the level history."""

from __future__ import annotations

import datetime as dt

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

from market_risk import explain  # noqa: E402
from market_risk import history as hist_mod  # noqa: E402

W, H = 1100, 1300
CREDIT_NOTE_H, PANEL_NOTE_H = 94, 142  # room for the 'what it means' strips
DAILY_H = 1480 + CREDIT_NOTE_H + PANEL_NOTE_H
NAVY = "#14263f"
BG = "#eef2f6"
INK = "#1d2939"
SUB = "#5b6576"
GRID = "#dfe5ec"
BLUE = "#2b63ad"
RED = "#c0392b"
GREEN_LINE = "#127a4a"
UP, DOWN = "#127a4a", "#c0392b"
LEVEL = {
    "완화": ("#127a4a", "#ddf3e8", "#3cc68a"),
    "주의": ("#a87800", "#fbf3d6", "#f2c94c"),
    "경계": ("#c8621a", "#fbe6d6", "#f2994a"),
    "위험": ("#c0392b", "#f9dede", "#eb5757"),
    "보류": ("#6b7587", "#eceff3", "#b8c0cc"),
}
ORDER = ("완화", "주의", "경계", "위험", "보류")
WEEKDAY = "월화수목금토일"


def _font() -> None:
    for name in ("Noto Sans CJK KR", "Noto Sans KR", "NanumGothic"):
        if any(name == f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False


def fx(x: float) -> float:
    return x / W


_CUR_H = [H]
_SHIFT = [0]  # added to every y: rows below an inserted strip keep their own coordinates


def fy(y: float) -> float:
    return 1 - (y + _SHIFT[0]) / _CUR_H[0]


class Canvas:
    def __init__(self, height: int = H):
        _font()
        _CUR_H[0] = height
        _SHIFT[0] = 0
        self.h = height
        self.fig = plt.figure(figsize=(W / 100, height / 100), dpi=100)
        self.fig.patch.set_facecolor(BG)

    def box(self, x, y, w, h, fc="white", r=14, ec="none"):
        p = FancyBboxPatch(
            (fx(x), fy(y + h)),
            fx(w),
            h / self.h,
            boxstyle=f"round,pad=0,rounding_size={r / W}",
            transform=self.fig.transFigure,
            fc=fc,
            ec=ec,
            zorder=-10,
        )
        self.fig.patches.append(p)

    def rect(self, x, y, w, h, fc):
        self.box(x, y, w, h, fc=fc, r=0.01)

    def text(self, x, y, s, size=13, color=INK, weight="normal", ha="left", va="center"):
        self.fig.text(
            fx(x), fy(y), s, fontsize=size * 0.75, color=color, weight=weight, ha=ha, va=va
        )

    def axes(self, x, y, w, h):
        ax = self.fig.add_axes((fx(x), fy(y + h), fx(w), h / self.h))
        ax.set_facecolor("none")
        for s in ax.spines.values():
            s.set_visible(False)
        ax.tick_params(length=0, labelsize=8, colors=SUB)
        return ax

    def header(self, title, subtitle):
        self.rect(0, 0, W, 120, NAVY)
        self.text(36, 48, title, 30, "white", "bold")
        self.text(36, 92, subtitle, 15, "#c9d3e0")
        x = 676
        for lv in ORDER:
            self.fig.text(fx(x), fy(50), "●", fontsize=11, color=LEVEL[lv][2], va="center")
            self.text(x + 20, 50, lv, 15, "white", "bold")
            x += 80

    def banner(self, level, title, sub):
        ink, bg, _ = LEVEL.get(level, LEVEL["보류"])
        self.box(28, 138, 1042, 108, bg)
        self.text(50, 172, title, 25, ink, "bold")
        self.text(50, 218, sub, 17, INK)

    def meaning(self, x, y, w, h, lines):
        """Tinted strip inside a panel: what the panel's state means, in plain words."""
        self.box(x, y, w, h, fc="#f3f6fa", r=8)
        self.text(x + 14, y + 19, "무슨 뜻이야?", 13, BLUE, "bold")
        for i, s in enumerate(lines):
            self.text(x + 14, y + 43 + i * 23, s, 14, INK)

    def footer(self, lines, y=1238):
        for i, s in enumerate(lines):
            self.text(34, y + i * 30, s, 13, SUB)

    def save(self, path):
        self.fig.savefig(path, dpi=200, facecolor=BG)
        plt.close(self.fig)


def _sign(v: float, fmt: str) -> str:
    return ("+" if v > 0 else "−" if v < 0 else "±") + format(abs(v), fmt)


def _md(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x.month}/{x.day}"


def _kdate(d: str) -> str:
    x = dt.date.fromisoformat(d)
    return f"{x.year}.{x.month:02d}.{x.day:02d} {WEEKDAY[x.weekday()]}요일"


def _line(ax, xs, ys, color, labels=None):
    ax.plot(range(len(xs)), ys, color=color, lw=2, marker="o", ms=5, zorder=3)
    ax.set_xticks([0, len(xs) - 1] if labels is None else range(len(xs)))
    ax.set_xticklabels([xs[0], xs[-1]] if labels is None else xs)


def daily(snap: dict, narr: dict, path) -> None:
    c = Canvas(DAILY_H)
    lv = snap["judgment"]["level"]
    c.header(
        "미국 금융시장 위험 점검",
        f"{_kdate(snap['report_date'])}   /   미국 {_md(snap['session'])} 마감   ·   "
        f"신용스프레드 {_md(snap['oas_date'])} 기준",
    )
    c.banner(lv, f"{lv}  |  {narr['headline']}", narr["subline"])

    # quote cards
    q = snap["quotes"]
    cards = [
        ("나스닥 종합", f"{q['nasdaq']['last']:,.2f}", q["nasdaq"]["chg_pct"], "%"),
        ("S&P 500", f"{q['spx']['last']:,.2f}", q["spx"]["chg_pct"], "%"),
        ("WTI · 배럴당", f"${q['wti']['last']:,.2f}", q["wti"]["chg_pct"], "%"),
        ("미국 10년물", f"{q['ust10']['last']:.2f}%", q["ust10"]["chg_bp"], "bp"),
    ]
    for i, ((name, val, chg, unit), key) in enumerate(
        zip(cards, ("nasdaq", "spx", "wti", "ust10"), strict=True)
    ):
        x = 28 + i * 263.5
        c.box(x, 263, 252, 137)
        c.text(x + 18, 291, name, 16, SUB, "bold")
        qd = q[key].get("date")
        if qd and qd != snap["session"]:
            c.text(x + 234, 291, f"{_md(qd)} 기준", 12, SUB, ha="right")
        c.text(x + 18, 334, val, 30, INK, "bold")
        if unit == "%":
            s, col = _sign(chg, ".2f") + "%", UP if chg >= 0 else DOWN
        else:
            word = "강" if chg > 0 else "약" if chg < 0 else "보합"
            s, col = f"{word} {_sign(chg, '.0f')}bp", SUB
        c.text(x + 18, 373, s, 17, col, "bold")

    # credit spreads
    c.box(28, 417, 1042, 310 + CREDIT_NOTE_H)
    oas = snap["oas"]
    chgs = {k: round((v[-1][1] - v[0][1]) * 100) for k, v in oas.items()}
    if all(v < 0 for v in chgs.values()):
        ctitle = "전 등급 축소"
    elif all(v > 0 for v in chgs.values()):
        ctitle = "전 등급 확대"
    else:
        ctitle = "등급별 혼조"
    c.text(48, 454, f"신용스프레드  |  {ctitle}", 22, INK, "bold")
    first, last = oas["hy"][0][0], oas["hy"][-1][0]
    c.text(1045, 455, f"{_md(first)} – {_md(last)}  /  등급별 독립 축 (%)", 13, SUB, ha="right")
    for i, (k, name) in enumerate(
        (("hy", "하이일드 전체"), ("bb", "BB"), ("b", "B"), ("ccc", "CCC 이하"))
    ):
        x = 46 + i * 256
        series = oas[k]
        c.text(x, 501, name, 15, SUB, "bold")
        c.text(x, 537, f"{series[-1][1]:.2f}%", 21, INK, "bold")
        col = GREEN_LINE if chgs[k] < 0 else RED if chgs[k] > 0 else SUB
        c.text(x + 230, 537, f"{_sign(chgs[k], '.0f')}bp", 16, col, "bold", ha="right")
        ax = c.axes(x + 10, 568, 210, 85)
        ys = [v for _, v in series]
        _line(ax, [_md(d) for d, _ in series], ys, BLUE)
        ax.set_yticks([min(ys), max(ys)])
        ax.set_yticklabels([f"{min(ys):.2f}", f"{max(ys):.2f}"])
        ax.grid(axis="y", color=GRID)
    c.text(48, 696, narr.get("credit_note", ""), 15, SUB)
    c.meaning(42, 717, 1014, 86, explain.credit(chgs))
    _SHIFT[0] = CREDIT_NOTE_H

    # VIX term structure
    v = snap["vix"]
    c.box(28, 742, 513, 321 + PANEL_NOTE_H)
    c.text(48, 777, narr.get("vix_title") or snap["vol_stats"]["title"], 21, INK, "bold")
    c.fig.text(fx(48), fy(815), "●", fontsize=9, color=BLUE, va="center")
    c.text(64, 815, f"현물  {v[-1][1]:.2f}", 13, SUB)
    c.fig.text(fx(170), fy(815), "●", fontsize=9, color=GREEN_LINE, va="center")
    c.text(186, 815, f"{snap['vx2_label']}  {v[-1][2]:.4f}", 13, SUB)
    ax = c.axes(78, 845, 420, 120)
    dates = [_md(d) for d, _, _ in v]
    _line(ax, dates, [s for _, s, _ in v], BLUE, labels=True)
    ax.plot(range(len(v)), [f for _, _, f in v], color=GREEN_LINE, lw=2, marker="o", ms=5)
    ax.grid(axis="y", color=GRID)
    vs = snap["vol_stats"]
    gcol = RED if vs["gap"] > 0 else GREEN_LINE
    c.text(
        48,
        1014,
        f"현물 − {snap['vx2_short']}  {_sign(vs['gap'], '.2f')}p   ·   "
        f"역전 {vs['inversion_days']}일",
        17,
        gcol,
        "bold",
    )
    c.text(
        48,
        1043,
        f"{snap['vx2_short']} 정산가 {_sign(vs['vx2_chg_pct'], '.2f')}%   ·   "
        f"연속 상승 {vs['vx2_up_streak']}일",
        14,
        SUB,
    )
    c.meaning(42, 1062, 485, 130, explain.vix(vs, snap["vx2_short"]))

    g = snap.get("gamma") or {}
    if g.get("flip"):
        _gamma_panel(c, snap, g)
    else:
        _ma_panel(c, snap)
    _SHIFT[0] = CREDIT_NOTE_H + PANEL_NOTE_H

    # overnight news (what moved the market), then the next-event scenario
    c.box(28, 1080, 1042, 158)
    c.text(48, 1110, "간밤 시장을 움직인 뉴스", 20, INK, "bold")
    c.text(48, 1150, "•  " + narr["news_1"], 15, INK)
    c.text(48, 1186, "•  " + narr["news_2"], 15, INK)
    if narr.get("news_3"):
        c.text(48, 1219, "•  " + narr["news_3"], 15, INK)

    c.box(28, 1255, 1042, 128)
    c.text(48, 1285, narr["scenario_title"], 20, INK, "bold")
    c.text(48, 1324, narr["scenario_line1"], 15, INK)
    c.text(48, 1357, narr["scenario_line2"], 15, SUB)

    c.footer(
        [
            "자료  FRED (지수·유가·금리, ICE BofA OAS) · Cboe VIX/VX · "
            + ("미국 재무부 · " if snap["quotes"]["ust10"].get("source") else "")
            + (
                f"{(snap.get('gamma') or {}).get('source') or 'Cboe'} 옵션 · "
                if (snap.get("gamma") or {}).get("flip")
                else ""
            )
            + narr.get("news_sources", "")
            + "   /   1bp = 0.01%p"
        ],
        y=1420,
    )
    c.save(path)


def history(hist: dict, report_date: str, path, note: str) -> None:
    c = Canvas()
    days = sorted(hist["days"].items())
    first, last = days[0][0], days[-1][0]
    span = (dt.date.fromisoformat(last) - dt.date.fromisoformat(first)).days + 1
    c.header(
        "시장 위험 판정의 변화",
        f"{_md(first).replace('/', '.')} – {_md(last).replace('/', '.')}   /   한국 보고일 기준"
        f"   ·   첫 점검부터 {span}일간",
    )
    segs = hist_mod.segments(hist)
    cur = segs[-1]
    if len(segs) >= 2:
        prev = segs[-2]
        title = f"{_md(prev['end'])} {prev['level']}에서 {_md(cur['start'])} {cur['level']}로 전환"
    else:
        title = f"{cur['level']} 유지"
    c.banner(cur["level"], title, note)

    # level chart: last 30 report days
    c.box(28, 264, 1042, 388)
    c.text(48, 298, "날짜별 종합 판단", 22, INK, "bold")
    c.text(1045, 300, "위로 갈수록 위험 수준이 높음", 13, SUB, ha="right")
    shown = days[-30:]
    ax = c.axes(120, 330, 925, 235)
    ax.set_ylim(-0.4, 3.4)
    ax.set_xlim(-0.6, len(shown) - 0.4)
    ax.set_yticks(range(4))
    ax.set_yticklabels(["완화", "주의", "경계", "위험"], fontsize=11, weight="bold")
    for t, lv in zip(ax.get_yticklabels(), ("완화", "주의", "경계", "위험"), strict=True):
        t.set_color(LEVEL[lv][0])
    ax.tick_params(axis="y", pad=40)
    ax.grid(axis="y", color=GRID)
    ax.set_xticks(range(len(shown)))
    ax.set_xticklabels([str(dt.date.fromisoformat(d).day) for d, _ in shown], fontsize=9)
    run_x, run_y = [], []

    def flush():
        if run_x:
            ax.plot(run_x, run_y, color="#9aa7b8", lw=2, zorder=2)

    for i, (_, lv) in enumerate(shown):
        if lv == "보류":
            flush()
            run_x, run_y = [], []
            ax.axvspan(i - 0.45, i + 0.45, color="#e3e8ee", zorder=1)
            ax.text(i, 1.5, "보\n류", ha="center", va="center", fontsize=8, color=SUB)
            continue
        y = ("완화", "주의", "경계", "위험").index(lv)
        run_x.append(i)
        run_y.append(y)
        ax.scatter([i], [y], s=110, color=LEVEL[lv][0], zorder=3)
    flush()

    cnt = hist_mod.counts({"days": dict(shown)})
    for i, lv in enumerate(ORDER):
        x = 28 + i * 211
        c.box(x, 668, 198, 77)
        c.text(x + 16, 706, lv, 16, LEVEL[lv][0], "bold")
        c.text(x + 180, 706, f"{cnt.get(lv, 0)}일", 22, INK, "bold", ha="right")

    c.box(28, 762, 1042, 395)
    c.text(48, 795, "판정이 바뀐 시점", 22, INK, "bold")
    for i, sg in enumerate(segs[-6:]):
        y = 847 + i * 53
        rng = (
            _md(sg["start"])
            if sg["start"] == sg["end"]
            else f"{_md(sg['start'])} – {_md(sg['end'])}"
        )
        c.text(50, y, rng, 16, INK, "bold")
        c.text(245, y, sg["level"], 16, LEVEL[sg["level"]][0], "bold")
        c.text(333, y, (sg["note"] or "")[:52], 15, INK)
        if i < 5:
            c.fig.add_artist(
                plt.Line2D(
                    [fx(48), fx(1048)],
                    [fy(y + 26)] * 2,
                    color=GRID,
                    lw=1,
                    transform=c.fig.transFigure,
                )
            )
    c.footer(
        [
            "기준  매일 오전 점검의 종합 판정(완화·주의·경계·위험, 자료 부족 시 보류). "
            "보류는 선을 끊었어.",
            "11/24~12/19 판정은 이전 리포트 이미지에서 옮겨 적은 값이야.",
            "주말을 포함한 보고일 수이며, '완화'는 위험이 줄었다는 뜻이야. "
            "시장의 안전을 보장하지 않아.",
        ],
        y=1190,
    )
    c.save(path)


def _gap_line(c, prev, now):
    txt = (
        f"전일 {_sign(prev, '.2f')}p  →  {_sign(now, '.2f')}p"
        if prev is not None
        else (f"S&P 500 − 기준선  {_sign(now, '.2f')}p")
    )
    c.text(576, 1014, txt, 17, GREEN_LINE if now >= 0 else RED, "bold")


def _ma_panel(c, snap):
    """S&P 500 vs its 50-day average (used when the gamma flip estimate is unavailable)."""
    s = snap["spx_ma"]
    c.box(556, 742, 514, 321 + PANEL_NOTE_H)
    above = s[-1][1] >= s[-1][2]
    c.text(576, 777, f"S&P 500, 50일선 {'위' if above else '아래'}", 21, INK, "bold")
    c.fig.text(fx(576), fy(815), "●", fontsize=9, color=BLUE, va="center")
    c.text(592, 815, "S&P 500", 13, SUB)
    c.fig.text(fx(680), fy(815), "●", fontsize=9, color=RED, va="center")
    c.text(696, 815, f"50일 평균  {s[-1][2]:,.2f}", 13, SUB)
    ax = c.axes(610, 845, 420, 120)
    _line(ax, [_md(d) for d, _, _ in s], [p for _, p, _ in s], BLUE, labels=True)
    ax.plot(range(len(s)), [m for _, _, m in s], color=RED, lw=2, marker="o", ms=5)
    ax.grid(axis="y", color=GRID)
    _gap_line(c, s[-2][1] - s[-2][2], s[-1][1] - s[-1][2])
    c.text(576, 1043, "감마 플립 추정 실패로 50일 이동평균으로 대체", 14, SUB)
    c.meaning(570, 1062, 486, 130, explain.moving_average(above))


def _gamma_panel(c, snap, g):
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
    if crossed:
        word = "상향 돌파" if above else "하향 이탈"
    else:
        word = "위" if above else "아래"
    c.box(556, 742, 514, 321 + PANEL_NOTE_H)
    c.text(576, 777, f"S&P 500, 감마 플립 {word}", 21, INK, "bold")
    c.fig.text(fx(576), fy(815), "●", fontsize=9, color=BLUE, va="center")
    c.text(592, 815, "S&P 500", 13, SUB)
    c.fig.text(fx(680), fy(815), "●", fontsize=9, color=RED, va="center")
    c.text(696, 815, f"감마 플립  {fl:,.2f}", 13, SUB)
    ax = c.axes(610, 845, 420, 120)
    _line(ax, [_md(d) for d, _, _ in rows], [p for _, p, _ in rows], BLUE, labels=True)
    pts = [(i, f) for i, (_, _, f) in enumerate(rows) if f is not None]
    ax.plot([i for i, _ in pts], [f for _, f in pts], color=RED, lw=2, marker="o", ms=5)
    ax.grid(axis="y", color=GRID)
    _gap_line(c, prev, spot - fl)
    src = g.get("source") or "Cboe"
    c.text(576, 1043, f"감마 플립은 {src} 옵션 미결제약정 기반 추정치", 14, SUB)
    c.meaning(570, 1062, 486, 130, explain.gamma(spot, fl, crossed))
