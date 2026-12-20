"""Tests for conceptual emoji inputs: grapheme clustering, slugs, typing, and color rendering."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PIL import Image

from antisearch_mill.bare_input import superlative_problem
from antisearch_mill.emoji import (
    emoji_image,
    graphemes,
    has_emoji,
    is_emoji_cluster,
    slug_for_category,
)
from antisearch_mill.fonts import metrics, resolve_font
from antisearch_mill.oracle import normalize_category
from antisearch_mill.phone import phone_spec
from antisearch_mill.publisher.input_topic import topic_problem
from antisearch_mill.publisher.pools import pool_id, read_pool
from antisearch_mill.publisher.tags import tiktok_caption
from antisearch_mill.render import Layout, build_filtergraph, layout_frame, render_clip, wrap_chars
from antisearch_mill.timeline import build_timeline, midtype_chars, start_mid_typing

EMOJI_BATCH = ("🌧️☕", "🌙", "⏳", "🔥", "❤️", "💀", "🕯️📖", "🌊🌌", "🌱🕰️", "🎧🌧️")


def test_graphemes_keep_emoji_sequences_intact():
    assert graphemes("🌙") == ["🌙"]
    assert graphemes("❤️") == ["❤️"]
    assert graphemes("🌧️☕") == ["🌧️", "☕"]
    assert graphemes("🕯️📖") == ["🕯️", "📖"]
    assert graphemes("🌱🕰️") == ["🌱", "🕰️"]
    assert graphemes("❤️‍🔥") == ["❤️‍🔥"]
    assert graphemes("hello") == ["h", "e", "l", "l", "o"]
    assert graphemes("café") == ["c", "a", "f", "é"]


def test_has_emoji_and_cluster_detection():
    for em in EMOJI_BATCH:
        assert has_emoji(em)
        for g in graphemes(em):
            assert is_emoji_cluster(g)
            assert emoji_image(g, 54) is not None

    for plain in ("first sip of coffee", "café", "3am", "80s horror movie", "a → b", "#1", "100%"):
        assert not has_emoji(plain)


def test_pool_id_emoji_slugs_are_deterministic_and_collision_free():
    ids = [pool_id(em) for em in EMOJI_BATCH]
    assert len(set(ids)) == len(EMOJI_BATCH)
    for jid in ids:
        assert jid.startswith("p-u")
        assert jid.isascii()
        assert len(jid) > 3

    assert pool_id("🌙") == "p-u1f319"
    assert pool_id("🌧️☕") == "p-u1f327-u2615"
    assert pool_id("❤️") == "p-u2764"
    # Mixed text + emoji never collides with plain text
    assert pool_id("coffee ☕") == "p-coffee-u2615"
    assert pool_id("coffee ☕") != pool_id("coffee")
    # Existing ASCII / Latin slugs stay 100% identical
    assert pool_id("first sip of coffee") == "p-first-sip-of-coffee"
    assert pool_id("café") == "p-caf"
    assert pool_id("café", lang="es") == "es-caf"
    assert slug_for_category("3am") == "3am"


def test_timeline_types_by_grapheme_cluster_and_supports_midtype():
    tl_heart = build_timeline("❤️", "unconditional love", fps=30, style="app", wait="fixed", typing="human")
    typed_heart = [s.text for s in tl_heart.states if s.kind == "typing" and s.text]
    assert typed_heart == ["❤️"]
    assert midtype_chars("❤️") == 1
    assert start_mid_typing(tl_heart).typed == "❤️"

    tl_rain = build_timeline("🌧️☕", "a good book by the window", fps=30, style="app", wait="fixed", typing="human")
    typed_rain = [s.text for s in tl_rain.states if s.kind == "typing" and s.text]
    assert typed_rain == ["🌧️", "🌧️☕"]
    assert midtype_chars("🌧️☕") == 1
    tl_mid = start_mid_typing(tl_rain)
    assert tl_mid.states[0].kind == "typing"
    assert tl_mid.states[0].text == "🌧️"

    # Non-emoji timeline still types one character per step
    tl_ascii = build_timeline("rain", "petrichor", fps=30, style="word", pause_s=2.0)
    assert [s.text for s in tl_ascii.states if s.kind == "typing" and s.text] == ["r", "ra", "rai", "rain"]


def test_metrics_and_layout_handle_emoji_and_keep_ascii_identical():
    font = resolve_font()
    lay = Layout()
    fm = metrics(font, lay.font_px)

    w_one = fm.width("🌙")
    w_two = fm.width("🌧️☕")
    assert w_one > lay.font_px * 0.9
    assert abs(w_two - 2 * w_one) < 1e-6

    assert wrap_chars("🌧️☕", fm, w_one + 1) == ["🌧️", "☕"]

    frame = layout_frame("🌧️☕", "typing", True, fm, lay)
    assert len(frame.lines) == 1
    assert frame.cursor is not None
    # Caret lands right after the emoji line, never overlapping it
    assert frame.cursor.x >= frame.lines[0].x + int(w_two) - 1


def test_non_emoji_filtergraph_has_no_movie_overlays(tmp_path: Path):
    font = resolve_font()
    lay = Layout()
    tl = build_timeline("first sip of coffee", "clarity", fps=30, style="app", wait="fixed", typing="human")
    graph = build_filtergraph(tl, font, lay, tmp_path)
    assert "movie=" not in graph
    assert "drawtext=" in graph


def test_emoji_inputs_pass_publisher_language_guard():
    from antisearch_mill.publisher.guard import input_problem

    for em in EMOJI_BATCH:
        assert input_problem(em, {"PUBLISHER_LANGUAGE": "en"}) is None
    assert input_problem("coffee ☕", {"PUBLISHER_LANGUAGE": "en"}) is None
    # Non-English words with or without emoji are still rejected under PUBLISHER_LANGUAGE=en
    assert input_problem("café ☕", {"PUBLISHER_LANGUAGE": "en"}) is not None
    assert input_problem("mañana", {"PUBLISHER_LANGUAGE": "en"}) is not None


def test_emoji_inputs_pass_guards_and_captions():
    for em in EMOJI_BATCH:
        norm = normalize_category(em)
        assert norm == em
        assert superlative_problem(norm) is None
        assert topic_problem(norm) is None
        cap = tiktok_caption(norm, "earthshine")
        assert cap == f"{em} → earthshine"


def test_emoji_batch_present_in_tiktok_concept_pool():
    pool_inputs = [c for c, _ in read_pool(Path("queue/pools/tiktok_concept.txt"))]
    for em in EMOJI_BATCH:
        assert em in pool_inputs


@pytest.mark.ffmpeg
def test_render_clip_renders_colored_emoji_pixels(tmp_path: Path):
    font = resolve_font()
    lay = Layout(width=540, height=960, fps=15)
    phone = phone_spec({"PUBLISHER_CLIP_FRAME": "phone"})
    tl = build_timeline("🌧️☕", "a good book by the window", fps=15, style="app", wait="fixed", typing="human")
    mp4 = tmp_path / "emoji.mp4"
    info = render_clip(tl, mp4, font_path=font, layout=lay, phone=phone)
    assert info.width == 540 and info.height == 960 and info.size_bytes > 0

    typing_state = [s for s in tl.states if s.kind == "typing" and s.text == "🌧️☕"][-1]
    png = tmp_path / "frame.png"
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(mp4), "-vf", f"select=eq(n\\,{typing_state.start})", "-vframes", "1", str(png),
        ],
        check=True,
    )
    im = Image.open(png).convert("RGB")
    colorful = sum(1 for r, g, b in im.get_flattened_data() if max(r, g, b) - min(r, g, b) > 35)
    assert colorful > 50, f"expected colored emoji pixels, got {colorful}"
