"""Deterministic grapheme clustering, emoji codepoint slugs, and color-emoji rendering.

Clips on GitHub Actions ubuntu-24.04 runners cannot assume a system color-emoji font is
installed. This module bundles Twemoji 15.1.0 72x72 RGBA PNGs in
`assets/twemoji-72x72.zip` (CC-BY 4.0) so color emojis render identically on every host,
with an optional fallback to system NotoColorEmoji.ttf for any unbundled sequence (e.g.
country flags or skin-tone variants).

Non-emoji ASCII / Latin / Spanish strings bypass the emoji path completely so existing
clips and slugs stay 100% unchanged.
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS_ZIP = Path(__file__).resolve().parent / "assets" / "twemoji-72x72.zip"
SYSTEM_EMOJI_FONTS = (
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/noto/NotoColorEmoji.ttf",
)

_ZWJ = "\u200d"
_VS16 = "\ufe0f"
_VS15 = "\ufe0e"
_KEYCAP = "\u20e3"
_SKIN_TONES = frozenset(chr(cp) for cp in range(0x1F3FB, 0x1F400))
_REGIONAL_START, _REGIONAL_END = 0x1F1E6, 0x1F1FF
_TAG_START, _TAG_END = 0xE0020, 0xE007F

# Small sidebearing around each square emoji glyph so adjacent emojis (e.g. 🌧️☕)
# breathe naturally and the caret lands cleanly after the glyph.
EMOJI_ADVANCE_SCALE = 1.08
# Aligns the top of a size×size emoji glyph with the cap-height / cursor box
# (cursor box runs from baseline - 0.87*em to baseline + 0.18*em).
EMOJI_ASCENT_FRAC = 0.85


def _is_regional(ch: str) -> bool:
    cp = ord(ch)
    return _REGIONAL_START <= cp <= _REGIONAL_END


def _is_tag(ch: str) -> bool:
    cp = ord(ch)
    return _TAG_START <= cp <= _TAG_END


def _is_combining(ch: str) -> bool:
    return unicodedata.category(ch) in ("Mn", "Mc")


def graphemes(text: str) -> list[str]:
    """Split `text` into user-perceived grapheme clusters.

    Keeps emoji variation selectors (FE0F), keycaps (20E3), skin-tone modifiers,
    ZWJ sequences, regional indicator flag pairs, and combining marks intact.
    For plain ASCII / NFC Latin text, returns one-character strings identical to `list(text)`.
    """
    if not text:
        return []
    clusters: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        # Pair regional indicators into a single flag cluster.
        if _is_regional(ch) and i + 1 < n and _is_regional(text[i + 1]):
            clusters.append(text[i : i + 2])
            i += 2
            continue
        buf = ch
        i += 1
        while i < n:
            nxt = text[i]
            if nxt in (_VS16, _VS15, _KEYCAP) or nxt in _SKIN_TONES or _is_tag(nxt) or _is_combining(nxt):
                buf += nxt
                i += 1
                continue
            if nxt == _ZWJ and i + 1 < n:
                buf += nxt + text[i + 1]
                i += 2
                continue
            break
        clusters.append(buf)
    return clusters


@lru_cache(maxsize=1)
def _zip_names() -> frozenset[str]:
    if not ASSETS_ZIP.is_file():
        return frozenset()
    with zipfile.ZipFile(ASSETS_ZIP, "r") as zf:
        return frozenset(zf.namelist())


def _twemoji_candidates(cluster: str) -> tuple[str, ...]:
    """Candidate Twemoji PNG filenames for a grapheme cluster (exact first, then FE0F-stripped)."""
    cps = [f"{ord(c):x}" for c in cluster]
    exact = "-".join(cps) + ".png"
    no_vs = "-".join(cp for cp in cps if cp != "fe0f") + ".png"
    return (exact,) if exact == no_vs else (exact, no_vs)


def _twemoji_name(cluster: str) -> str | None:
    """Matching PNG filename in twemoji-72x72.zip, or None if not an emoji / not bundled."""
    if not cluster or _VS15 in cluster:
        return None
    # Never hijack bare ASCII digits, #, *, letters, spaces, or common text punctuation.
    if len(cluster) == 1 and ord(cluster) < 0x80:
        return None
    names = _zip_names()
    for cand in _twemoji_candidates(cluster):
        if cand in names:
            return cand
    return None


def _is_unicode_emoji_cp(cp: int) -> bool:
    return (
        0x1F300 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x23E9 <= cp <= 0x23FA
        or cp in (0x231A, 0x231B, 0x2328, 0x23CF, 0x25AA, 0x25AB, 0x25B6, 0x25C0, 0x25FB, 0x25FC, 0x25FD, 0x25FE)
    )


def is_emoji_cluster(cluster: str) -> bool:
    """True when `cluster` should be rendered as a color emoji glyph."""
    if not cluster or _VS15 in cluster:
        return False
    if len(cluster) == 1 and ord(cluster) < 0x80:
        return False
    if _twemoji_name(cluster) is not None:
        return True
    if _VS16 in cluster or _KEYCAP in cluster or _ZWJ in cluster:
        return True
    if len(cluster) == 2 and _is_regional(cluster[0]) and _is_regional(cluster[1]):
        return True
    return any(_is_unicode_emoji_cp(ord(c)) for c in cluster)


def has_emoji(text: str) -> bool:
    """Fast check: True if `text` contains at least one color-emoji grapheme cluster."""
    if not text or text.isascii():
        return False
    return any(is_emoji_cluster(g) for g in graphemes(text))


def slug_for_category(category: str, *, max_len: int = 60) -> str:
    """Deterministic ASCII slug for `category`.

    - Non-emoji inputs with ASCII alphanumerics keep the exact legacy slug
      `re.sub(r"[^a-z0-9]+", "-", category).strip("-")[:max_len]`.
    - Emoji-containing (or ASCII-empty) inputs encode emoji / non-ASCII clusters as
      lowercase hex codepoint tokens (e.g. `🌙` -> `u1f319`, `🌧️☕` -> `u1f327-u2615`)
      so distinct emoji inputs never produce an empty slug or collide.
    """
    legacy = re.sub(r"[^a-z0-9]+", "-", category.lower()).strip("-")
    if not has_emoji(category) and legacy:
        return legacy[:max_len]

    tokens: list[str] = []
    ascii_buf: list[str] = []

    def flush_ascii() -> None:
        if not ascii_buf:
            return
        part = re.sub(r"[^a-z0-9]+", "-", "".join(ascii_buf).lower()).strip("-")
        if part:
            tokens.append(part)
        ascii_buf.clear()

    for cluster in graphemes(category):
        if is_emoji_cluster(cluster):
            flush_ascii()
            cps = [f"u{ord(c):x}" for c in cluster if c != _VS16]
            if cps:
                tokens.append("-".join(cps))
        elif cluster.isascii():
            ascii_buf.append(cluster)
        else:
            # Non-ASCII non-emoji char (e.g. accented letter in mixed or pure non-Latin input)
            if legacy:
                ascii_buf.append(cluster)
            else:
                flush_ascii()
                tokens.append("-".join(f"u{ord(c):x}" for c in cluster))
    flush_ascii()
    return "-".join(tokens)[:max_len].strip("-")


def emoji_advance(size: int) -> float:
    return size * EMOJI_ADVANCE_SCALE


@lru_cache(maxsize=256)
def _load_twemoji_png(filename: str) -> Image.Image | None:
    if not ASSETS_ZIP.is_file():
        return None
    with zipfile.ZipFile(ASSETS_ZIP, "r") as zf:
        try:
            raw = zf.read(filename)
        except KeyError:
            return None
    return Image.open(io.BytesIO(raw)).convert("RGBA")


@lru_cache(maxsize=1)
def _system_emoji_font() -> ImageFont.FreeTypeFont | None:
    for path in SYSTEM_EMOJI_FONTS:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, 109)
            except OSError:
                continue
    return None


@lru_cache(maxsize=256)
def emoji_image(cluster: str, size: int) -> Image.Image | None:
    """Crisp `size x size` RGBA image for an emoji grapheme cluster, or None."""
    name = _twemoji_name(cluster)
    if name is not None:
        base = _load_twemoji_png(name)
        if base is not None:
            return base.resize((size, size), Image.Resampling.LANCZOS)

    sys_font = _system_emoji_font()
    if sys_font is not None:
        tmp = Image.new("RGBA", (220, 180), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((10, 130), cluster, font=sys_font, embedded_color=True, anchor="ls")
        bbox = tmp.getbbox()
        if bbox:
            crop = tmp.crop(bbox)
            w, h = crop.size
            scale = size / max(w, h)
            nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
            resized = crop.resize((nw, nh), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.alpha_composite(resized, ((size - nw) // 2, (size - nh) // 2))
            return canvas
    return None


def _runs(text: str) -> list[tuple[bool, str]]:
    """Split `text` into alternating (is_emoji, segment) runs."""
    out: list[tuple[bool, str]] = []
    plain: list[str] = []
    for g in graphemes(text):
        if is_emoji_cluster(g):
            if plain:
                out.append((False, "".join(plain)))
                plain.clear()
            out.append((True, g))
        else:
            plain.append(g)
    if plain:
        out.append((False, "".join(plain)))
    return out


def measure_text(text: str, font: ImageFont.FreeTypeFont, size: int) -> float:
    """Advance width of `text`, matching `font.getlength` when there are no emojis."""
    if not text:
        return 0.0
    if not has_emoji(text):
        return float(font.getlength(text))
    total = 0.0
    for is_em, seg in _runs(text):
        if is_em:
            total += emoji_advance(size)
        else:
            total += float(font.getlength(seg))
    return total


def parse_ffmpeg_color(color: str) -> tuple[int, int, int, int]:
    """Convert `0xRRGGBB` or `0xRRGGBB@alpha` into an RGBA 4-tuple."""
    rgb_part, _, alpha_part = color.partition("@")
    hex_str = rgb_part.removeprefix("0x").removeprefix("#")
    r, g, b = int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16)
    a = round(float(alpha_part) * 255) if alpha_part else 255
    return (r, g, b, max(0, min(255, a)))


def render_text_line(
    text: str,
    font: ImageFont.FreeTypeFont,
    size: int,
    color_rgba: tuple[int, int, int, int],
) -> tuple[Image.Image, int]:
    """Render a single line containing color emojis (and optional text) to a tight RGBA image.

    Returns `(image, baseline_y)` where `baseline_y` is the y-offset of the text baseline
    inside `image`, so placing the image at `(placed.x, placed.baseline - baseline_y)`
    aligns both text and emoji glyphs with the ffmpeg `y_align=baseline` coordinate system.
    """
    ascent, descent = font.getmetrics()
    top_pad = max(ascent, round(size * EMOJI_ASCENT_FRAC)) + 4
    bot_pad = max(descent, round(size * (1.0 - EMOJI_ASCENT_FRAC))) + 4
    width = max(1, round(measure_text(text, font, size)) + 4)
    height = top_pad + bot_pad
    baseline_y = top_pad

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    x = 0.0
    adv = emoji_advance(size)
    side = (adv - size) / 2.0
    em_y = round(baseline_y - size * EMOJI_ASCENT_FRAC)

    for is_em, seg in _runs(text):
        if is_em:
            glyph = emoji_image(seg, size)
            if glyph is not None:
                img.alpha_composite(glyph, (round(x + side), em_y))
            x += adv
        else:
            draw.text((x, baseline_y), seg, font=font, fill=color_rgba, anchor="ls")
            x += float(font.getlength(seg))

    return img, baseline_y
