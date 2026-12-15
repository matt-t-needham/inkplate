"""Text people typed (event titles, todos, bingo squares), drawn and measured
with emoji. Pillow has no font fallback: a character the text font lacks comes
out as an empty box. Such characters are drawn from Noto Emoji instead, which
is outline art, so it takes the text's ink and stays sharp on the panel.

Measure with length() whatever is drawn with draw(), or cuts and wraps land
in the wrong place. Text without emoji draws exactly as ImageDraw.text does."""
import re
from functools import lru_cache

from PIL import ImageDraw, ImageFont

import config

EMOJI_SCALE = 0.86   # an emoji fills its em; at this share it sits level with the capitals
EMOJI_WEIGHT = 500   # of 300-700: the strokes match DejaVu's
# Sequences are cut to their first emoji: joining them needs libraqm's text
# shaping, which the image doesn't have. Dropped: variation selectors, the
# keycap mark, skin tones, flag tags, and a joiner with what it joins on.
_MODIFIERS = re.compile("[︎️⃣\U0001f3fb-\U0001f3ff\U000e0020-\U000e007f]")
_JOINED = re.compile("‍[←-\U0001ffff]?")


@lru_cache(maxsize=64)
def _emoji_font(size: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(config.FONT_EMOJI_PATH, size, layout_engine=ImageFont.Layout.BASIC)
    f.set_variation_by_axes([EMOJI_WEIGHT])
    return f


@lru_cache(maxsize=4096)
def _has(path: str, ch: str) -> bool:
    """Whether the font file draws `ch` as anything but its missing-glyph box
    (what U+FFFF, never a character, draws as)."""
    f = ImageFont.truetype(path, 40, layout_engine=ImageFont.Layout.BASIC)
    glyph, box = f.getmask(ch), f.getmask("￿")
    return glyph.size != box.size or bytes(glyph) != bytes(box)


def _runs(text: str, font) -> list[tuple[str, ImageFont.FreeTypeFont]]:
    """`text` as (piece, font to draw it in), in order."""
    if text.isascii():
        return [(text, font)]
    text = _MODIFIERS.sub("", _JOINED.sub("", text))
    emoji = _emoji_font(max(1, round(font.size * EMOJI_SCALE)))
    runs: list[tuple[str, ImageFont.FreeTypeFont]] = []
    for ch in text:
        f = emoji if not _has(font.path, ch) and _has(config.FONT_EMOJI_PATH, ch) else font
        if runs and runs[-1][1] is f:
            runs[-1] = (runs[-1][0] + ch, f)
        else:
            runs.append((ch, f))
    return runs


def length(d: ImageDraw.ImageDraw, text: str, font) -> float:
    return sum(d.textlength(piece, font=f) for piece, f in _runs(text, font))


def draw(d: ImageDraw.ImageDraw, xy, text: str, font, fill, anchor: str, **halo) -> None:
    """ImageDraw.text for the anchors l/m horizontally and s/m vertically."""
    runs = _runs(text, font)
    if len(runs) == 1 and runs[0][1] is font:
        d.text(xy, runs[0][0], font=font, fill=fill, anchor=anchor, **halo)
        return
    x, y = xy
    if anchor[0] == "m":
        x -= length(d, text, font) / 2
    if anchor[1] == "m":     # to the text font's baseline, which both fonts sit on
        y += (d.textbbox((0, 0), "H", font=font, anchor="lm")[1]
              - d.textbbox((0, 0), "H", font=font, anchor="ls")[1])
    for piece, f in runs:
        d.text((x, y), piece, font=f, fill=fill, anchor="ls", **halo)
        x += d.textlength(piece, font=f)
