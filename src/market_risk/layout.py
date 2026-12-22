"""Phone-first page layout on matplotlib.

A page is 1080 units wide and a text size is given in those units, so on a 390pt phone screen a
size of 32 reads at about 11.5pt. Blocks stack top to bottom; text wraps at spaces, and a page
that grows past ``MAX_H`` continues on a new image so nothing shrinks to fit the screen.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import font_manager  # noqa: E402
from matplotlib import pyplot as plt  # noqa: E402
from matplotlib.backends.backend_agg import RendererAgg  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

W = 1080
MAX_H = 2100  # about the tallest image a phone shows at full width
MARGIN, PAD, GAP = 28, 34, 22
OUT_DPI = 400 / 3  # 1440 px wide

NAVY = "#14263f"
BG = "#eef2f6"
INK = "#1d2939"
SUB = "#5b6576"
GRID = "#dfe5ec"
# Price direction, as Korean brokerage apps show it: up is red, down is blue.
UP, DOWN = "#d6333a", "#1f63c9"
# Chart lines stay out of red and blue so those two colours only ever mean up and down.
LINE_A, LINE_B = "#14263f", "#e08a00"
ACCENT = "#2b63ad"
STALE_BG, STALE_INK = "#ffe9a8", "#6b4600"


class TextTooWide(ValueError):
    pass


def _font() -> None:
    for name in ("Noto Sans CJK KR", "Noto Sans KR", "NanumGothic"):
        if any(name == f.name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False


_MEASURE: dict = {}


def text_width(s: str, size: float, weight: str) -> float:
    if not _MEASURE:
        _font()
        _MEASURE["r"] = RendererAgg(10, 10, 100)
    prop = font_manager.FontProperties(
        family=plt.rcParams["font.family"], size=size * 0.72, weight=weight
    )
    return _MEASURE["r"].get_text_width_height_descent(s, prop, ismath=False)[0]


def wrap(s: str, size: float, weight: str, width: float) -> list[str]:
    """Break at spaces (Korean words stay whole); a single over-long word breaks anywhere."""
    lines: list[str] = []
    line = ""
    for word in str(s).split():
        cand = f"{line} {word}" if line else word
        if text_width(cand, size, weight) <= width:
            line = cand
            continue
        if line:
            lines.append(line)
        line = ""
        for ch in word:
            if line and text_width(line + ch, size, weight) > width:
                lines.append(line)
                line = ""
            line += ch
    return lines + [line] if line else lines or [""]


class Text:
    def __init__(self, s, size=32, color=INK, weight="normal", ha="left", max_lines=None):
        self.s, self.size, self.color, self.weight = str(s), size, color, weight
        self.ha, self.max_lines = ha, max_lines

    def height(self, w):
        self.lines = wrap(self.s, self.size, self.weight, w)
        if self.max_lines and len(self.lines) > self.max_lines:
            room = int(len(self.s) * self.max_lines / len(self.lines))
            raise TextTooWide(f"{len(self.s)} characters, room for about {room}: {self.s}")
        return len(self.lines) * self.size * 1.45

    def draw(self, page, x, y, w, h):
        step = self.size * 1.45
        x = {"left": x, "center": x + w / 2, "right": x + w}[self.ha]
        for i, line in enumerate(self.lines):
            page.put(x, y + step * (i + 0.5), line, self.size, self.color, self.weight, self.ha)


class Gap:
    def __init__(self, h):
        self.h = h

    def height(self, w):
        return self.h

    def draw(self, page, x, y, w, h):
        pass


class Badge:
    def __init__(self, s, size=28, bg=STALE_BG, color=STALE_INK):
        self.s, self.size, self.bg, self.color = s, size, bg, color

    def height(self, w):
        return self.size * 1.8

    def draw(self, page, x, y, w, h):
        tw = min(w, text_width(self.s, self.size, "bold") + 32)
        page.box(x, y, tw, self.size * 1.8, self.bg, 12)
        page.put(x + 16, y + self.size * 0.9, self.s, self.size, self.color, "bold")


class Chart:
    """``plot(ax)`` draws into axes that leave room for tick labels inside the block."""

    def __init__(self, h, plot, left=78, bottom=44):
        self.h, self.plot, self.left, self.bottom = h, plot, left, bottom

    def height(self, w):
        return self.h

    def draw(self, page, x, y, w, h):
        ax = page.axes(x + self.left, y + 10, w - self.left - 16, h - self.bottom - 10)
        self.plot(ax)


class Gauge:
    """A bar from a centre line (the average): right and red above it, left and blue below."""

    LIMIT = 30  # percent at which the bar is full

    def __init__(self, pct: float):
        self.pct = pct

    def height(self, w):
        return 40

    def draw(self, page, x, y, w, h):
        page.box(x, y + 4, w, 30, "#eef2f6", 12)
        half = w / 2
        bar = min(abs(self.pct) / self.LIMIT, 1) * half
        if bar >= 1:
            left = x + half if self.pct >= 0 else x + half - bar
            page.box(left, y + 4, bar, 30, UP if self.pct >= 0 else DOWN, min(8, bar / 2))
        page.box(x + half - 3, y, 6, 38, INK, 2)


class Row:
    """Side-by-side columns of equal width; cards in a row share the tallest height."""

    def __init__(self, items, gap=GAP):
        self.items, self.gap = items, gap

    def _cw(self, w):
        return (w - self.gap * (len(self.items) - 1)) / len(self.items)

    def height(self, w):
        return max(i.height(self._cw(w)) for i in self.items)

    def draw(self, page, x, y, w, h):
        cw = self._cw(w)
        for n, item in enumerate(self.items):
            item.draw(page, x + n * (cw + self.gap), y, cw, h)


class Card:
    def __init__(self, items, bg="white", pad=PAD, gap=6):
        self.items, self.bg, self.pad, self.gap = [i for i in items if i], bg, pad, gap

    def height(self, w):
        self.hs = [i.height(w - 2 * self.pad) for i in self.items]
        return sum(self.hs) + self.gap * (len(self.hs) - 1) + 2 * (self.pad - 6)

    def draw(self, page, x, y, w, h):
        self.height(w)
        if self.bg:
            page.box(x, y, w, h, self.bg, 24)
        cy = y + self.pad - 6
        for item, ih in zip(self.items, self.hs, strict=True):
            item.draw(page, x + self.pad, cy, w - 2 * self.pad, ih)
            cy += ih + self.gap


class Page:
    def __init__(self, h):
        _font()
        self.h = h
        self.fig = plt.figure(figsize=(W / 100, h / 100), dpi=100)
        self.fig.patch.set_facecolor(BG)

    def box(self, x, y, w, h, fc="white", r=24):
        self.fig.patches.append(
            FancyBboxPatch(
                (x / W, 1 - (y + h) / self.h),
                w / W,
                h / self.h,
                boxstyle=f"round,pad=0,rounding_size={r / W}",
                mutation_aspect=W / self.h,
                transform=self.fig.transFigure,
                fc=fc,
                ec="none",
                zorder=-10,
            )
        )

    def put(self, x, y, s, size, color=INK, weight="normal", ha="left"):
        self.fig.text(
            x / W,
            1 - y / self.h,
            s,
            fontsize=size * 0.72,
            color=color,
            weight=weight,
            ha=ha,
            va="center",
            parse_math=False,
        )

    def axes(self, x, y, w, h):
        ax = self.fig.add_axes((x / W, 1 - (y + h) / self.h, w / W, h / self.h))
        ax.set_facecolor("none")
        for s in ax.spines.values():
            s.set_visible(False)
        ax.tick_params(length=0, labelsize=24 * 0.72, colors=SUB)
        return ax


def render(out_dir, stem: str, title: str, subtitle: str, blocks: list) -> list[str]:
    """Stack ``blocks`` under a title bar, split into as many images as needed.

    Writes ``<stem>.png``, ``<stem>_2.png``, ... and returns those file names."""
    _font()
    inner = W - 2 * MARGIN
    head = Card([Text(title, 52, "white", "bold"), Text(subtitle, 30, "#c9d3e0")], bg=None, gap=0)
    head_h = head.height(W)
    pages: list[list] = [[]]
    used = head_h + GAP
    for b in blocks:
        if not b:
            continue
        h = b.height(inner)
        if pages[-1] and used + h + GAP > MAX_H:
            pages.append([])
            used = head_h + GAP
        pages[-1].append((b, h))
        used += h + GAP
    names = []
    for n, chunk in enumerate(pages):
        total = head_h + GAP + sum(h + GAP for _, h in chunk) + 6
        page = Page(total)
        page.box(0, 0, W, head_h, NAVY, 0.01)
        head.draw(page, 0, 0, W, head_h)
        if len(pages) > 1:
            page.put(W - PAD, 56, f"{n + 1}/{len(pages)}", 30, "#c9d3e0", ha="right")
        y = head_h + GAP
        for b, h in chunk:
            b.draw(page, MARGIN, y, inner, h)
            y += h + GAP
        name = f"{stem}.png" if n == 0 else f"{stem}_{n + 1}.png"
        page.fig.savefig(Path(out_dir) / name, dpi=OUT_DPI, facecolor=BG)
        plt.close(page.fig)
        names.append(name)
    return names
