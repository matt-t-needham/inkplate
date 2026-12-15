"""Emoji in text people typed (emoji_text)."""
from PIL import Image, ImageDraw

import emoji_text
import screens


def _drawn(text, anchor="ls", xy=(20, 60)):
    img = Image.new("RGB", (700, 100), "white")
    emoji_text.draw(ImageDraw.Draw(img), xy, text, screens._font(28), (0, 0, 0), anchor)
    return img


def _ink(img):
    return img.convert("L").point(lambda v: 255 if v < 128 else 0).getbbox()


def test_an_emoji_is_drawn_not_boxed_and_a_sequence_is_its_first_emoji():
    box = _drawn("Pay Day \uffff").tobytes()       # U+FFFF: the font's missing-glyph box
    assert _drawn("Pay Day \U0001f4b0").tobytes() != box
    assert _drawn("Pay Day \U0001f4b0") != _drawn("Pay Day \U0001f697")
    # A woman in lotus position, medium skin: three joined onto the first.
    assert _drawn("\U0001f9d8\U0001f3fd\u200d\u2640\ufe0f x").tobytes() == _drawn("\U0001f9d8 x").tobytes()


def test_a_title_with_emoji_is_cut_where_it_is_drawn_to_end():
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    f = screens._font(28)
    words = ["\U0001f382\U0001f382\U0001f382", "birthday", "\U0001f389\U0001f389", "dinner"]
    whole = emoji_text.length(d, " ".join(words), f)
    for room in range(60, int(whole), 7):
        text = screens._fit_words(d, words, f, room)
        assert text.endswith("\u2026")
        assert _ink(_drawn(text))[2] <= 20 + room + 1, (room, text)


def test_an_emoji_keeps_the_line_where_the_anchor_puts_it():
    """Text beside an emoji sits where it does without one, at every
    anchor the screens use."""
    for anchor in ("ls", "lm", "mm"):
        plain, mixed = (_drawn(t, anchor, (300, 50)) for t in ("HHHH", "HH\U0001f4b0"))
        left = _ink(mixed)[0]
        first_h = _ink(mixed.crop((left, 0, left + 20, 100)))
        assert (first_h[1], first_h[3]) == (_ink(plain)[1], _ink(plain)[3]), anchor
