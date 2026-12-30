"""Phone-first page layout on matplotlib.

A page is 1080 units wide and a text size is given in those units, so on a 390pt phone screen a
size of 34 reads at about 12.3pt. Blocks stack top to bottom; text wraps at spaces, and a page
that grows past ``MAX_H`` continues on a new image so nothing shrinks to fit the screen.

The look (docs/card_design.md) is a printed market sheet: a white page, sections opened by an ink
rule instead of boxed cards, and a masthead in the colour of the day's risk level.
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import font_manager  # noqa: E402
from matplotlib import pyplot as plt  # noqa: E402
from matplotlib.backends.backend_agg import RendererAgg  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

W = 1080
MAX_H = 2160  # about the tallest image a phone shows at full width
MARGIN = 48
SECTION_GAP = 48
OUT_DPI = 400 / 3  # 1440 px wide

BG = "#ffffff"
INK = "#14181f"
SUB = "#566070"
RULE = "#d9dee5"
GRID = "#e4e8ed"
BAND = "#e7eaee"  # neutral fill behind chart lines
# Price direction, as Korean brokerage apps show it: up is red, down is blue.
UP, DOWN = "#d6333a", "#1f63c9"
# Chart lines stay out of red and blue so those two colours only ever mean up and down.
LINE_A, LINE_B = "#14181f", "#d07c00"
STALE_BG, STALE_INK = "#ffe9a8", "#6b4600"
# Masthead of each risk level: background, main text, quieter text (tinted from the background).
FIELD = {
    "완화": ("#0d6b42", "#ffffff", "#c4e6d5"),
    "주의": ("#f4c534", "#231a00", "#5a4500"),
    "경계": ("#f08b3e", "#261000", "#5c2a00"),
    "위험": ("#9c1f17", "#ffffff", "#f6cdc8"),
    "보류": ("#48525f", "#ffffff", "#d3d9e0"),
}

FONTS = Path(__file__).parent / "fonts"
WEIGHTS = {"Regular": 400, "SemiBold": 600, "ExtraBold": 800}
NORMAL, BOLD, HEAVY = 400, 600, 800


class TextTooWide(ValueError):
    pass


def _font() -> None:
    """Pretendard from this package; a glyph it lacks comes from an installed Korean font."""
    if "font" in _MEASURE:
        return
    known = {f.name for f in font_manager.fontManager.ttflist}
    names = []
    if all((FONTS / f"Pretendard-{w}.otf").exists() for w in WEIGHTS):
        for name, weight in WEIGHTS.items():
            entry = font_manager.FontEntry(
                fname=str(FONTS / f"Pretendard-{name}.otf"),
                name="Pretendard Cards",  # own name: an installed Pretendard cannot shadow it
                style="normal",
                variant="normal",
                weight=weight,
                stretch="normal",
                size="scalable",
            )
            font_manager.fontManager.ttflist.append(entry)
        names.append("Pretendard Cards")
    names += [n for n in ("Noto Sans CJK KR", "Noto Sans KR", "NanumGothic") if n in known][:1]
    if names:
        plt.rcParams["font.family"] = names
    plt.rcParams["axes.unicode_minus"] = False
    # the installed fallback font has no 600 or 800 weight; its bold is what we want there
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    _MEASURE["font"] = names


_MEASURE: dict = {}


def text_width(s: str, size: float, weight: int) -> float:
    _font()
    if "r" not in _MEASURE:
        _MEASURE["r"] = RendererAgg(10, 10, 100)
    prop = font_manager.FontProperties(
        family=plt.rcParams["font.family"], size=size * 0.72, weight=weight
    )
    return _MEASURE["r"].get_text_width_height_descent(s, prop, ismath=False)[0]


def wrap(s: str, size: float, weight: int, width: float) -> list[str]:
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


def balance(s: str, size: float, weight: int, width: float) -> list[str]:
    """``wrap`` without a lone last word, in the same number of lines."""
    lines = wrap(s, size, weight, width)
    for part in range(95, 45, -5):
        if len(lines) < 2 or text_width(lines[-1], size, weight) > width * 0.3:
            break
        tried = wrap(s, size, weight, width * part / 100)
        if len(tried) > len(lines):
            break
        lines = tried
    return lines


class Text:
    def __init__(self, s, size=34, color=INK, weight=NORMAL, ha="left", max_lines=None, lead=1.42):
        self.s, self.size, self.color, self.weight = str(s), size, color, weight
        self.ha, self.max_lines, self.lead = ha, max_lines, lead

    def height(self, w):
        self.lines = balance(self.s, self.size, self.weight, w)
        if self.max_lines and len(self.lines) > self.max_lines:
            room = int(len(self.s) * self.max_lines / len(self.lines))
            raise TextTooWide(f"{len(self.s)} characters, room for about {room}: {self.s}")
        return len(self.lines) * self.size * self.lead

    def draw(self, page, x, y, w, h):
        self.height(w)
        step = self.size * self.lead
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


class Rule:
    """A hairline between the rows of one section."""

    def __init__(self, color=RULE, thick=2, space=14):
        self.color, self.thick, self.space = color, thick, space

    def height(self, w):
        return self.thick + 2 * self.space

    def draw(self, page, x, y, w, h):
        page.box(x, y + self.space, w, self.thick, self.color, 0.01)


class Badge:
    def __init__(self, s, size=30, bg=STALE_BG, color=STALE_INK):
        self.s, self.size, self.bg, self.color = s, size, bg, color

    def height(self, w):
        return self.size * 1.7

    def draw(self, page, x, y, w, h):
        tw = min(w, text_width(self.s, self.size, BOLD) + 28)
        page.box(x, y, tw, self.size * 1.7, self.bg, 8)
        page.put(x + 14, y + self.size * 0.85, self.s, self.size, self.color, BOLD)


class Chart:
    """``plot(ax)`` draws into axes that leave room for tick labels inside the block."""

    def __init__(self, h, plot, left=78, bottom=46):
        self.h, self.plot, self.left, self.bottom = h, plot, left, bottom

    def height(self, w):
        return self.h

    def draw(self, page, x, y, w, h):
        ax = page.axes(x + self.left, y + 10, w - self.left - 16, h - self.bottom - 10)
        self.plot(ax)


class Gauge:
    """A bar from a centre line (the average): right and red above it, left and blue below.

    Gauges with one ``limit`` can be compared by eye; ``scale`` prints that limit underneath."""

    BAR = 36

    def __init__(self, pct: float, limit: float = 30, scale: bool = False):
        self.pct, self.limit, self.scale = pct, limit, scale

    def height(self, w):
        return self.BAR + 12 + (44 if self.scale else 0)

    def draw(self, page, x, y, w, h):
        half = w / 2
        page.box(x, y + 6, w, self.BAR, BAND, 0.01)
        bar = min(abs(self.pct) / self.limit, 1) * half
        if bar >= 1:
            left = x + half if self.pct >= 0 else x + half - bar
            page.box(left, y + 6, bar, self.BAR, UP if self.pct >= 0 else DOWN, 0.01)
        page.box(x + half - 3, y, 6, self.BAR + 12, INK, 0.01)
        if self.scale:
            cy = y + self.BAR + 12 + 24
            page.put(x, cy, f"{self.limit:.0f}% 낮음", 28, SUB)
            page.put(x + half, cy, "평균", 28, INK, BOLD, "center")
            page.put(x + w, cy, f"{self.limit:.0f}% 높음", 28, SUB, ha="right")


class LevelScale:
    """The four risk levels in order, today's one filled in."""

    def __init__(self, levels, now: str):
        self.levels, self.now = levels, now

    def height(self, w):
        return 64

    def draw(self, page, x, y, w, h):
        bg, ink, quiet = FIELD.get(self.now, FIELD["보류"])
        cw = w / len(self.levels)
        page.box(x, y + 58, w, 3, quiet, 0.01)
        for i, name in enumerate(self.levels):
            on = name == self.now
            if on:
                page.box(x + i * cw, y, cw, 61, ink, 0.01)
            page.put(x + (i + 0.5) * cw, y + 31, name, 32, bg if on else quiet,
                     HEAVY if on else BOLD, "center")  # fmt: skip


class Row:
    """Side-by-side columns: equal ones, or by ``widths`` (a number under 1 is a share of the
    row, a larger one is units, None takes what is left). Short columns can be centred."""

    def __init__(self, items, gap=32, widths=None, middle=False):
        self.items, self.gap, self.widths, self.middle = items, gap, widths, middle

    def _cols(self, w):
        free = w - self.gap * (len(self.items) - 1)
        if not self.widths:
            return [free / len(self.items)] * len(self.items)
        cols = [None if c is None else c * free if c < 1 else c for c in self.widths]
        rest = (free - sum(c for c in cols if c)) / max(cols.count(None), 1)
        return [rest if c is None else c for c in cols]

    def height(self, w):
        self.hs = [i.height(c) for i, c in zip(self.items, self._cols(w), strict=True)]
        return max(self.hs)

    def draw(self, page, x, y, w, h):
        self.height(w)
        for item, c, ih in zip(self.items, self._cols(w), self.hs, strict=True):
            item.draw(page, x, y + ((h - ih) / 2 if self.middle else 0), c, ih)
            x += c + self.gap


class Stack:
    def __init__(self, items, gap=6):
        self.items, self.gap = [i for i in items if i], gap

    def height(self, w):
        self.hs = [i.height(w) for i in self.items]
        return sum(self.hs) + self.gap * max(len(self.hs) - 1, 0)

    def draw(self, page, x, y, w, h):
        self.height(w)
        for item, ih in zip(self.items, self.hs, strict=True):
            item.draw(page, x, y, w, ih)
            y += ih + self.gap


class Section(Stack):
    """A titled part of the page: an ink rule across the column, then the heading.

    Right under the masthead the rule would double its edge, so ``write`` turns it off there."""

    TOP = 26
    rule = True

    def __init__(self, title, items, gap=10, note: str | None = None):
        head = [Text(title, 46, INK, HEAVY, lead=1.3)]
        if note:
            head.append(Text(note, 30, SUB))
        super().__init__(head + [Gap(14 - gap)] + items, gap)

    def height(self, w):
        return super().height(w) + self.TOP

    def draw(self, page, x, y, w, h):
        if self.rule:
            page.box(x, y, w, 5, INK, 0.01)
        super().draw(page, x, y + self.TOP, w, h - self.TOP)


def ruled(rows: list, space=14) -> list:
    """The rows with a hairline between each two."""
    out = []
    for r in rows:
        out += [Rule(space=space), r] if out else [r]
    return out


def labelled(label: str, body, color=INK, width=190) -> Row:
    """A row of the deck's one table form: what it is on the left, what it says on the right."""
    if isinstance(body, str):
        body = Text(body, 34)
    return Row([Text(label, 34, color, HEAVY), body], gap=20, widths=[width, None])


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

    def put(self, x, y, s, size, color=INK, weight=NORMAL, ha="left"):
        """One line of text whose capitals and digits are centred on ``y``.

        Placed by its baseline, so lines of one size always sit level with each other."""
        self.fig.text(
            x / W,
            1 - (y + size * 0.355) / self.h,
            s,
            fontsize=size * 0.72,
            color=color,
            weight=weight,
            ha=ha,
            va="baseline",
            parse_math=False,
        )

    def axes(self, x, y, w, h):
        ax = self.fig.add_axes((x / W, 1 - (y + h) / self.h, w / W, h / self.h))
        ax.set_facecolor("none")
        for s in ax.spines.values():
            s.set_visible(False)
        ax.tick_params(length=0, labelsize=28 * 0.72, colors=SUB)
        return ax


@dataclasses.dataclass
class Sheet:
    """One image, planned but not drawn: its place in the album is known only at the end."""

    name: str
    head: Stack  # block drawn on the masthead
    level: str
    blocks: list
    numbered: bool = True
    tag: str = ""  # says in words what the masthead colour means


HEAD_TOP, HEAD_BOTTOM = 40, 36


def _split(heights: list[float], room: float) -> list[int]:
    """Page number of each block: the fewest pages, then the most even ones."""
    n = len(heights)
    best = [(0, 0.0, 0)] + [(10**6, 0.0, 0)] * n  # pages, squared empty space, start of the last
    for end in range(1, n + 1):
        total = 0.0
        for start in range(end - 1, -1, -1):
            total += heights[start] + SECTION_GAP
            if total > room and start < end - 1:
                break
            pages, waste, _ = best[start]
            cand = (pages + 1, waste + max(room - total, 0) ** 2, start)
            best[end] = min(best[end], cand)
    out, end = [0] * n, n
    while end:
        pages, _, start = best[end]
        out[start:end] = [pages - 1] * (end - start)
        end = start
    return out


def plan(stem, title, subtitle, blocks, level="보류", head=None, tag="") -> list[Sheet]:
    """Sheets ``<stem>.png``, ``<stem>_2.png``, ... holding ``blocks`` in order."""
    blocks = [b for b in blocks if b]
    _, ink, quiet = FIELD.get(level, FIELD["보류"])
    head = head or Stack([Text(title, 60, ink, HEAVY, lead=1.25), Text(subtitle, 32, quiet)], gap=2)
    inner = W - 2 * MARGIN
    room = MAX_H - HEAD_TOP - HEAD_BOTTOM - head.height(inner) - SECTION_GAP
    where = _split([b.height(inner) for b in blocks], room)
    return [
        Sheet(
            f"{stem}.png" if n == 0 else f"{stem}_{n + 1}.png",
            head,
            level,
            [b for b, p in zip(blocks, where, strict=True) if p == n],
            tag=tag,
        )
        for n in range(max(where, default=0) + 1)
    ]


def write(out_dir, sheets: list[Sheet]) -> list[str]:
    """Draw the sheets, each with its place in the album; returns the file names."""
    album = [s for s in sheets if s.numbered]
    inner = W - 2 * MARGIN
    for s in sheets:
        bg, ink, quiet = FIELD.get(s.level, FIELD["보류"])
        hh = s.head.height(inner)
        head_h = HEAD_TOP + hh + HEAD_BOTTOM
        hs = [b.height(inner) for b in s.blocks]
        first = Section.TOP if s.blocks and isinstance(s.blocks[0], Section) else 0
        page = Page(head_h + sum(h + SECTION_GAP for h in hs) + SECTION_GAP - first)
        page.box(0, 0, W, head_h, bg, 0.01)
        s.head.draw(page, MARGIN, HEAD_TOP, inner, hh)
        at = f"{album.index(s) + 1} / {len(album)}" if s.numbered and len(album) > 1 else ""
        top = s.head.items[0]  # level with the masthead's first line
        cy = HEAD_TOP + top.size * top.lead / 2
        page.put(W - MARGIN, cy, at, 32, ink, BOLD, "right")
        page.put(W - MARGIN - (108 if at else 0), cy, s.tag, 32, quiet, BOLD, "right")
        y = head_h + SECTION_GAP - first
        if first:
            s.blocks[0].rule = False
        for b, h in zip(s.blocks, hs, strict=True):
            b.draw(page, MARGIN, y, inner, h)
            y += h + SECTION_GAP
        page.fig.savefig(Path(out_dir) / s.name, dpi=OUT_DPI, facecolor=BG)
        plt.close(page.fig)
    return [s.name for s in sheets]


def render(out_dir, stem: str, title: str, subtitle: str, blocks: list, level="보류") -> list[str]:
    return write(out_dir, plan(stem, title, subtitle, blocks, level))
