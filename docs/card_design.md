# Card design

How the daily market cards look and why. The values live in `src/market_risk/layout.py`; read this
before changing them. The design pass of 2026-12-30 followed the critique, typeset, layout and
craft-floor guides of the Impeccable skill (https://impeccable.style, Apache 2.0), used as reading
material: nothing of it is installed or needed at run time.

## Who reads it

One person who is new to finance terms, on a phone, in the morning, in the Telegram album. The
cover must work in 30 seconds; the other pages explain it.

## The idea: a printed market sheet

- **Masthead in the colour of the risk level.** Every image of the day carries it, so the level is
  visible from the album thumbnails. The words beside the page number say the same, never colour alone.
- **Rules, not boxes.** A thick ink rule and a heading open a section, hairlines separate its rows.
  No cards, no boxes inside boxes, no shadows, no gradients.
- **One table form.** What it is on the left, what it says on the right: signals, quotes, timetable,
  paths and history all use it (`labelled`, `Row`, `ruled`).
- **One biggest thing per page.** On the cover it is the risk level, then the SOXL price and move.

## Fixed choices of the user

- Up is red (`UP`), down is blue (`DOWN`). No other blue or bright red: chart lines are ink and
  amber, bands are grey.
- Large text for a phone, plain words, and a "무슨 뜻이야?" part under each indicator.
- The S&P 500 / gamma flip chart stays two solid lines.
- No sources named on the images.

## Rules

- Font: Pretendard (Regular, SemiBold, ExtraBold), kept in `src/market_risk/fonts/` under the SIL
  Open Font License. An installed Noto Sans CJK KR fills in glyphs it lacks.
- Sizes: running text 34 (32 in a table's second line), notes 30, section heading 46, page statement
  46-52. Nothing under 28 (axis labels).
- Contrast: 4.5:1 for text, 3:1 for large bold legends; a test checks every pair.
- More space above a heading than below it (`SECTION_GAP` 48 against 14).
- Five images a day, six when the level changes (the user's choice, 2026-12-30): cover, market,
  reading, SOXL, risk. Something new replaces something; it does not add a page.
- "더 알아둘 것" (from AgentNews) closes the overnight news on the market page.
- Pages break only between sections, into as few images as possible and evenly filled. Telegram
  takes at most 10 images in one album.
