"""Pure clip timeline.

`word` (default): empty cursor, typing, a still pause that keeps the typed
word, then the verdict.

`app` (`PUBLISHER_CLIP_STYLE=app`): a near-recording of the live screen.
The keyboard slides in, the word is typed, Enter clears the word and the
keyboard, the line moves once from 38% of the keyboard-shortened height to
38% of the full height, the pause is only the blinking caret, then the verdict.

Frame-indexed and deterministic: the typing jitter is seeded from the
category, so the same (category, verdict, pause, style) always renders the same clip.

Soul lock, 2026-09-25, approved by CoS, still in force for `word`: the thinking
pause is blank time with the typed input and a blinking caret only. No spinner,
no dots, no "thinking" text. This does not follow antisearch.ai. If the site adds
any of those, the `word` clip still does not. The site fetched that day hides
`.mirror` on submit and leaves `#cursor` blinking; the `word` clip keeps the
completed input up, because a blank caret for the whole wait does not read as
a question.

The word-stays lock is withdrawn for the `app` style (2026-09-26, Soul + Carlos).
On Enter the typed word vanishes with the keyboard, and the pause is only the
centered blinking caret. The pause length is still the measured oracle latency
and is not replaced with a fixed second.

Fixed wait (founder, 2026-09-26), `wait="fixed"`: the template clip. The
blinking-caret wait is WAIT_BLINKS whole caret blinks in every clip, whatever
the input, the verdict, or the real oracle latency. Only the typing and the
verdict may vary with length. This overrides the latency pause above, and only
for clips rendered with the fixed wait (phone frame or heartbeat audio).
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import random
from collections.abc import Mapping
from dataclasses import dataclass, replace

from .emoji import graphemes

logger = logging.getLogger(__name__)

MIN_SECONDS = 5.0  # about 5s; the visible wait is the point of the clip
MAX_SECONDS = 8.0  # about 8s; the old <=4s cap is lifted
MIN_PAUSE_S = 1.2
MAX_PAUSE_S = 3.5
DEFAULT_PAUSE_S = 2.0  # used only when the oracle call's latency was not recorded

LEAD_S = 0.30
CHAR_BASE_S = 0.065
CHAR_JITTER = 0.35
TYPING_CAP_S = 1.5
HOLD_AFTER_TYPING_S = 0.22
MIN_RESULT_S = 1.0

# `app` style. Target <=4s when the pause is short. Hard cap 5s: trim typing
# speed first, then the pre-typing keyboard slide. Never trim the pause.
# If the pause alone still blows the cap, the clip runs long and that is logged.
APP_TARGET_S = 4.0
APP_HARD_CAP_S = 5.0
APP_HOLD_S = 0.50  # the finished word holds still at least this long before Enter
APP_MIN_RESULT_S = 1.50
APP_SLIDE_IN_S = 0.30  # keyboard in, one linear move; trimmable down to nothing
APP_SLIDE_OUT_S = 0.30  # Enter: keyboard out and the line's one linear move
# Keyboard body on the 640 CSS-px phone: four key rows, no suggestion bar, no emoji row.
APP_KEYBOARD_CSS_H = 182
APP_KEYBOARD_FRAC = APP_KEYBOARD_CSS_H / 640

DEFAULT_CLIP_STYLE = "word"
CLIP_STYLES = ("word", "app", "saga")

# Saga clips: 3–4 chained screens plus an antisearch.ai outro.
SAGA_MIN_SECONDS = 8.0
SAGA_MAX_SECONDS = 11.0

# The product caret: CSS `blink 1.05s steps(1)`, 51% on.
BLINK_PERIOD_S = 1.05
BLINK_ON_FRACTION = 0.51

# Two blinks, 2.1s: blink, blink, verdict (Carlos, 2026-09-26; was three).
WAIT_BLINKS = 2
WAIT_S = WAIT_BLINKS * BLINK_PERIOD_S
WAITS = ("latency", "fixed")


def wait_frames(fps: int) -> int:
    """Frames of the fixed wait. Rounded up so the last blink's off phase is whole."""
    return math.ceil(round(WAIT_S * fps, 6))


@dataclass(frozen=True)
class State:
    start: int  # first frame, inclusive
    end: int  # last frame, exclusive
    kind: str  # "typing" | "dismiss" | "loading" | "calc" | "result"
    text: str
    cursor: bool


@dataclass(frozen=True)
class KeySegment:
    """Linear keyboard visibility over [start, end). 0 is offscreen, 1 is fully in."""

    start: int
    end: int
    k0: float
    k1: float


@dataclass(frozen=True)
class Timeline:
    fps: int
    total_frames: int
    states: tuple[State, ...]
    submit_frame: int
    verdict_frame: int
    pause_s: float
    style: str = DEFAULT_CLIP_STYLE
    keyboard: tuple[KeySegment, ...] = ()
    exceeded_cap: bool = False
    fixed_wait: bool = False
    # Chained (saga) clips: every Enter frame, one per input screen. Empty for single clips,
    # which use `submit_frame` alone.
    submit_frames: tuple[int, ...] = ()

    @property
    def duration_s(self) -> float:
        return self.total_frames / self.fps

    @property
    def typed(self) -> str:
        return next((s.text for s in reversed(self.states) if s.kind == "typing"), "")

    def keystroke_frames(self) -> list[int]:
        """The frame each typed character first appears on."""
        return [s.start for s in self.states if s.kind == "typing" and s.text]

    def segments(self) -> dict[str, int]:
        """Frames per part. `typing` runs to Enter and includes the slide-in and the hold."""
        # A calc clip splits the wait into input hold, formula and an empty beat (an
        # Instagram word reel has only the calc state); the wait still ends at the verdict.
        first = next(s for s in self.states if s.kind in ("loading", "calc"))
        return {
            "typing": self.submit_frame,
            "enter": first.start - self.submit_frame,
            "wait": self.verdict_frame - first.start,
            "verdict": self.total_frames - self.verdict_frame,
        }

    def keyboard_at(self, frame: int) -> float:
        """Visibility at one frame. Matches the renderer's linear expression."""
        for seg in self.keyboard:
            if seg.start <= frame < seg.end:
                return _segment_k(seg, frame)
        return 0.0


def _segment_k(seg: KeySegment, frame: int) -> float:
    span = seg.end - seg.start
    if span <= 1:
        return seg.k1
    return seg.k0 + (seg.k1 - seg.k0) * (frame - seg.start) / (span - 1)


def clip_style(env: Mapping[str, str] | None = None) -> str:
    """`PUBLISHER_CLIP_STYLE`: `word` (default), `app`, or `saga`. Blank means `word`."""
    source = os.environ if env is None else env
    raw = (source.get("PUBLISHER_CLIP_STYLE") or "").strip().lower()
    if not raw:
        return DEFAULT_CLIP_STYLE
    if raw not in CLIP_STYLES:
        raise ValueError(f"PUBLISHER_CLIP_STYLE={raw!r}; use word, app, or saga")
    return raw


def clamp_pause(seconds: float) -> float:
    """Wall-clock oracle latency, held inside the visible-wait window."""
    return min(MAX_PAUSE_S, max(MIN_PAUSE_S, seconds))


def pause_from_latency_ms(latency_ms: int | None, *, recorded: bool = True) -> float:
    """Pause length for one honest run. Unrecorded latency uses the 2.0s note, not a guess from a neighbour."""
    if not recorded or latency_ms is None:
        return DEFAULT_PAUSE_S
    return clamp_pause(latency_ms / 1000.0)


def pause_for_style(
    latency_ms: int | None,
    *,
    recorded: bool = True,
    style: str = DEFAULT_CLIP_STYLE,
    explicit: float | None = None,
) -> float:
    """Pause seconds for a style. `word` clamps; `app` keeps the measured latency."""
    if explicit is not None:
        return explicit
    if style == "app":
        if not recorded or latency_ms is None:
            return DEFAULT_PAUSE_S
        return max(0.0, latency_ms / 1000.0)
    return pause_from_latency_ms(latency_ms, recorded=recorded)


def _seed(category: str) -> int:
    return int.from_bytes(hashlib.sha256(category.encode("utf-8")).digest()[:8], "big")


def char_intervals(category: str, fps: int, budget_s: float) -> list[int]:
    """Per-character delay in frames (>=1), jittered, squeezed to fit budget_s."""
    clusters = graphemes(category)
    rng = random.Random(_seed(category))
    raw = [CHAR_BASE_S * (1 + rng.uniform(-CHAR_JITTER, CHAR_JITTER)) for _ in clusters]
    if clusters:
        # a beat before the first word lands, like a thumb finding the keyboard
        raw[0] *= 1.4
    total = sum(raw)
    cap = min(TYPING_CAP_S, budget_s)
    if total > cap:
        raw = [r * cap / total for r in raw]
    frames = [max(1, round(r * fps)) for r in raw]
    budget_frames = max(len(clusters), int(budget_s * fps))
    while sum(frames) > budget_frames and max(frames, default=1) > 1:
        i = frames.index(max(frames))
        frames[i] -= 1
    return frames


# Typing rhythm for the fixed-wait template (`PUBLISHER_CLIP_TYPING`).
#   legacy  every key about 65 ms, capped at 1.5 s: short words fly by
#   human   per key 70 + 550/len ms (about 180 ms for "thing", 95 ms for
#           "restaurant in barcelona"), +/-25% jitter, a longer beat after a
#           space, all capped at HUMAN_TYPING_CAP_S so long inputs stay short
#   steady  total 0.60 + 0.05 s per key, capped at STEADY_TYPING_CAP_S, even keys
TYPING_RHYTHMS = ("legacy", "human", "steady")
DEFAULT_TYPING = "human"
HUMAN_TYPING_CAP_S = 1.5  # the legacy cap: long inputs keep today's clip length
STEADY_TYPING_CAP_S = 1.6


def clip_typing(env: Mapping[str, str] | None = None) -> str:
    """`PUBLISHER_CLIP_TYPING`: `human` (default), `steady`, or `legacy`. Fixed-wait clips only."""
    source = os.environ if env is None else env
    raw = (source.get("PUBLISHER_CLIP_TYPING") or "").strip().lower()
    if not raw:
        return DEFAULT_TYPING
    if raw not in TYPING_RHYTHMS:
        raise ValueError(f"PUBLISHER_CLIP_TYPING={raw!r}; use human, steady, or legacy")
    return raw


def rhythm_intervals(category: str, fps: int, rhythm: str) -> list[int]:
    """Per-key frames for a rhythm. Appear times are rounded cumulatively, so the total holds."""
    if rhythm == "legacy":
        return char_intervals(category, fps, TYPING_CAP_S)
    if rhythm not in TYPING_RHYTHMS:
        raise ValueError(f"unknown typing rhythm {rhythm!r}; use human, steady, or legacy")
    clusters = graphemes(category)
    n = len(clusters)
    rng = random.Random(_seed(category))
    if rhythm == "human":
        base = (70.0 + 550.0 / n) / 1000.0
        raw = [base * (1 + rng.uniform(-0.25, 0.25)) for _ in clusters]
        for i in range(1, n):
            if clusters[i - 1] == " ":
                raw[i] *= 1.35  # the next word starts a beat later
        cap = HUMAN_TYPING_CAP_S
    else:
        base = (0.60 + 0.05 * n) / n
        raw = [base * (1 + rng.uniform(-0.12, 0.12)) for _ in clusters]
        cap = STEADY_TYPING_CAP_S
    raw[0] *= 1.3  # a thumb finding the first key
    total = sum(raw)
    if total > cap:
        raw = [r * cap / total for r in raw]
    frames: list[int] = []
    t = 0.0
    prev = 0
    for r in raw:
        t += r
        at = max(prev + 1, round(t * fps))
        frames.append(at - prev)
        prev = at
    return frames


def _human_char_frames(category: str, fps: int) -> list[int]:
    """Uncapped human keystrokes. The `app` hard cap trims these later if it must."""
    clusters = graphemes(category)
    rng = random.Random(_seed(category))
    raw = [CHAR_BASE_S * (1 + rng.uniform(-CHAR_JITTER, CHAR_JITTER)) for _ in clusters]
    if clusters:
        raw[0] *= 1.4
    return [max(1, round(r * fps)) for r in raw]


def _word_timeline(category: str, verdict: str, *, fps: int, pause_s: float) -> Timeline:
    pause_s = clamp_pause(pause_s)

    lead = round(LEAD_S * fps)
    hold = round(HOLD_AFTER_TYPING_S * fps)
    pause = max(1, round(pause_s * fps))
    min_result = round(MIN_RESULT_S * fps)
    intervals = char_intervals(category, fps, TYPING_CAP_S)
    typing_frames = sum(intervals)

    natural = lead + typing_frames + hold + pause + min_result
    total = max(natural, round(MIN_SECONDS * fps))
    cap = round(MAX_SECONDS * fps)
    if total > cap:
        # the verdict hold is the only slack; the pause is the measured wait and stays
        slack = total - cap
        min_result = max(1, min_result - slack)
        total = lead + typing_frames + hold + pause + min_result
    if total > cap:
        raise ValueError(f"category too long to type within {MAX_SECONDS}s: {len(category)} chars")

    appear: list[int] = []
    t = lead
    for step in intervals:
        t += step
        appear.append(t)
    submit = appear[-1] + hold  # the completed word holds, then the pause begins

    clusters = graphemes(category)
    states: list[State] = [State(0, appear[0], "typing", "", True)]
    for k in range(1, len(clusters) + 1):
        until = appear[k] if k < len(appear) else submit
        states.append(State(appear[k - 1], until, "typing", "".join(clusters[:k]), True))
    verdict_at = submit + pause
    # Pause lock: the completed input and the caret. No spinner, dots, or status word.
    states.append(State(submit, verdict_at, "loading", category, True))
    states.append(State(verdict_at, total, "result", verdict, False))

    return Timeline(
        fps=fps,
        total_frames=total,
        states=tuple(s for s in states if s.end > s.start),
        submit_frame=submit,
        verdict_frame=verdict_at,
        pause_s=pause / fps,
        style="word",
    )


def _fit_app(slide_in: int, intervals: list[int], fixed: int, cap: int) -> tuple[int, list[int]]:
    """Trim typing frames first, then the keyboard slide-in, down to the hard cap."""
    intervals = list(intervals)
    while slide_in + sum(intervals) + fixed > cap and max(intervals, default=1) > 1:
        i = intervals.index(max(intervals))
        intervals[i] -= 1
    while slide_in + sum(intervals) + fixed > cap and slide_in > 0:
        slide_in -= 1
    return slide_in, intervals


def _app_timeline(category: str, verdict: str, *, fps: int, pause_s: float) -> Timeline:
    # The measured wait is sacred. Do not clamp it into the word-style window.
    pause = max(1, round(max(0.0, pause_s) * fps))
    hold = max(1, round(APP_HOLD_S * fps))
    slide_out = max(1, round(APP_SLIDE_OUT_S * fps))
    result = max(1, round(APP_MIN_RESULT_S * fps))
    slide_in = max(0, round(APP_SLIDE_IN_S * fps))
    intervals = _human_char_frames(category, fps)
    fixed = hold + slide_out + pause + result
    cap = round(APP_HARD_CAP_S * fps)
    slide_in, intervals = _fit_app(slide_in, intervals, fixed, cap)
    total = slide_in + sum(intervals) + fixed
    exceeded = total > cap
    if exceeded:
        logger.warning(
            "app clip for %r is %.3fs, over the %.1fs cap (target %.1fs), after trimming typing "
            "and the keyboard slide; the %.3fs oracle pause was not cut",
            category,
            total / fps,
            APP_HARD_CAP_S,
            APP_TARGET_S,
            pause / fps,
        )
    return _app_states(
        category, verdict, fps=fps, slide_in=slide_in, intervals=intervals, hold=hold,
        slide_out=slide_out, pause=pause, result=result, exceeded=exceeded,
    )


def _app_fixed_timeline(category: str, verdict: str, *, fps: int, typing: str = "legacy") -> Timeline:
    """The template: the wait is always `wait_frames`, so there is no cap to trim toward."""
    intervals = rhythm_intervals(category, fps, typing)
    return _app_states(
        category, verdict, fps=fps,
        slide_in=max(0, round(APP_SLIDE_IN_S * fps)),
        intervals=intervals,
        hold=max(1, round(APP_HOLD_S * fps)),
        slide_out=max(1, round(APP_SLIDE_OUT_S * fps)),
        pause=wait_frames(fps),
        result=max(1, round(APP_MIN_RESULT_S * fps)),
        exceeded=False,
        fixed=True,
    )


def _app_states(
    category: str,
    verdict: str,
    *,
    fps: int,
    slide_in: int,
    intervals: list[int],
    hold: int,
    slide_out: int,
    pause: int,
    result: int,
    exceeded: bool,
    fixed: bool = False,
) -> Timeline:
    total = slide_in + sum(intervals) + hold + slide_out + pause + result
    appear: list[int] = []
    t = slide_in
    for step in intervals:
        t += step
        appear.append(t)
    submit = appear[-1] + hold  # full word holds, then Enter
    pause_at = submit + slide_out
    verdict_at = pause_at + pause

    clusters = graphemes(category)
    states: list[State] = [State(0, appear[0], "typing", "", True)]
    for k in range(1, len(clusters) + 1):
        until = appear[k] if k < len(appear) else submit
        states.append(State(appear[k - 1], until, "typing", "".join(clusters[:k]), True))
    # Enter: the word is gone. The keyboard and the line move during `dismiss`.
    # With the fixed wait the caret is also off here, so its first blink and the
    # first heartbeat land together on the first wait frame.
    states.append(State(submit, pause_at, "dismiss", "", not fixed))
    # Pause lock for `app`: the caret only. The typed word does not stay.
    states.append(State(pause_at, verdict_at, "loading", "", True))
    states.append(State(verdict_at, total, "result", verdict, False))

    if slide_in > 0:
        keyboard = (
            KeySegment(0, slide_in, 0.0, 1.0),
            KeySegment(slide_in, submit, 1.0, 1.0),
        )
    else:
        keyboard = (KeySegment(0, submit, 1.0, 1.0),)
    keyboard += (
        KeySegment(submit, pause_at, 1.0, 0.0),
        KeySegment(pause_at, total, 0.0, 0.0),
    )

    return Timeline(
        fps=fps,
        total_frames=total,
        states=tuple(s for s in states if s.end > s.start),
        submit_frame=submit,
        verdict_frame=verdict_at,
        pause_s=pause / fps,
        style="app",
        keyboard=keyboard,
        exceeded_cap=exceeded,
        fixed_wait=fixed,
    )


def _apply_calc_outro(tl: Timeline) -> Timeline:
    """After the verdict hold, append the antisearch.ai outro (calc clips only)."""
    from .saga import OUTRO, SAGA_OUTRO_S

    outro_f = max(1, round(SAGA_OUTRO_S * tl.fps))
    verdict = next(s for s in tl.states if s.kind == "result")
    outro_start = verdict.end
    new_total = outro_start + outro_f
    new_states: list[State] = []
    for st in tl.states:
        if st.kind == "result":
            new_states.append(State(verdict.start, outro_start, "result", verdict.text, False))
            new_states.append(State(outro_start, new_total, "result", OUTRO, False))
        else:
            new_states.append(st)
    return replace(tl, states=tuple(s for s in new_states if s.end > s.start), total_frames=new_total)


def _apply_calc_holds(tl: Timeline, category: str) -> Timeline:
    """Split the word-style pause into input hold, formula, empty-cursor beat."""
    from .calc_pause import calc_hold_frames

    loading = next(s for s in tl.states if s.kind == "loading")
    pre_f, post_f = calc_hold_frames(tl.fps)
    pause_frames = loading.end - loading.start
    calc_f = pause_frames - pre_f - post_f
    if calc_f < 1:
        raise ValueError(f"pause {pause_frames / tl.fps:.3f}s too short for calc holds")
    start = loading.start
    new_states: list[State] = []
    for st in tl.states:
        if st.kind != "loading":
            new_states.append(st)
            continue
        new_states.append(State(start, start + pre_f, "loading", category, True))
        new_states.append(State(start + pre_f, start + pre_f + calc_f, "calc", "", False))
        new_states.append(State(start + pre_f + calc_f, loading.end, "loading", "", True))
    return replace(tl, states=tuple(s for s in new_states if s.end > s.start))


def _carry_input_through_dismiss(tl: Timeline, category: str) -> Timeline:
    """`app` calc: the input rides down with the keyboard instead of vanishing at Enter.

    It then holds on the row the formula line and the verdict use, so nothing jumps."""
    states = tuple(
        State(s.start, s.end, "dismiss", category, True) if s.kind == "dismiss" else s for s in tl.states
    )
    return replace(tl, states=states)


def _word_timeline_ig(category: str, verdict: str, *, fps: int, pause_s: float) -> Timeline:
    """Instagram calc reel: no empty cursor, no input hold — formula field from frame 0."""
    pause_s = clamp_pause(pause_s)
    pause = max(1, round(pause_s * fps))
    min_result = round(MIN_RESULT_S * fps)
    total = max(pause + min_result, round(MIN_SECONDS * fps))
    cap = round(MAX_SECONDS * fps)
    if total > cap:
        min_result = max(1, min_result - (total - cap))
        total = pause + min_result
    verdict_at = pause
    states = (
        State(0, pause, "calc", category, False),
        State(pause, total, "result", verdict, False),
    )
    return Timeline(
        fps=fps,
        total_frames=total,
        states=states,
        submit_frame=0,
        verdict_frame=verdict_at,
        pause_s=pause / fps,
        style="word",
    )


def build_timeline(
    category: str,
    verdict: str,
    *,
    fps: int = 30,
    pause_s: float = DEFAULT_PAUSE_S,
    style: str = DEFAULT_CLIP_STYLE,
    wait: str = "latency",
    typing: str = "legacy",
    pause_mode: str = "blink",
    ig_calc: bool = False,
    outro: bool = True,
) -> Timeline:
    """`wait="fixed"` ignores `pause_s`: the wait is WAIT_BLINKS blinks in every clip.

    `outro=False` ends a calc clip on its verdict, with no antisearch.ai end screen (TikTok,
    2026-10-07: no on-screen URL, and the cover is the verdict, never the end screen).

    `typing` picks the fixed-wait `app` rhythm; every other path keeps its own.
    """
    if not category:
        raise ValueError("category is empty")
    if not verdict:
        raise ValueError("verdict is empty")
    if wait not in WAITS:
        raise ValueError(f"unknown wait {wait!r}; use latency or fixed")
    if style == "word":
        if ig_calc:
            tl = _word_timeline_ig(category, verdict, fps=fps, pause_s=pause_s)
            tl = _apply_calc_outro(tl)
            return tl
        if wait == "fixed":
            tl = _word_timeline(category, verdict, fps=fps, pause_s=wait_frames(fps) / fps)
            tl = replace(tl, fixed_wait=True)
        else:
            tl = _word_timeline(category, verdict, fps=fps, pause_s=pause_s)
        if pause_mode == "calc":
            tl = _apply_calc_holds(tl, category)
            if outro:
                tl = _apply_calc_outro(tl)
        return tl
    if style == "app":
        if wait == "fixed":
            tl = _app_fixed_timeline(category, verdict, fps=fps, typing=typing)
        else:
            tl = _app_timeline(category, verdict, fps=fps, pause_s=pause_s)
        if pause_mode == "calc":
            tl = _apply_calc_holds(tl, category)
            tl = _carry_input_through_dismiss(tl, category)
            if outro:
                tl = _apply_calc_outro(tl)
        return tl
    raise ValueError(f"unknown clip style {style!r}; use word or app")


# Mid-typing TikTok variant (Carlos + Soul, 2026-10-23): the clip opens with the input already
# partly typed in the field (keyboard fully in, no slide-in, no empty-field intro), then runs
# exactly like the original: the rest of the typing, Enter, the wait, the verdict.
MIDTYPE_FRACTION = 0.30


def midtype_chars(category: str, fraction: float = MIDTYPE_FRACTION) -> int:
    """Characters already in the field on frame 0: about `fraction`, at least 1, never all."""
    n = len(graphemes(category))
    if n <= 1:
        return n
    return min(n - 1, max(1, round(n * fraction)))


def start_mid_typing(tl: Timeline, fraction: float = MIDTYPE_FRACTION) -> Timeline:
    """Cut the head of a single-input `app` timeline so frame 0 is the frame the
    `midtype_chars`-th character appears. Every later frame is the original's, shifted."""
    if tl.style != "app" or tl.submit_frames:
        raise ValueError("the mid-typing variant needs a single-input app clip")
    typed = tl.typed
    k = midtype_chars(typed, fraction)
    cut = next(s.start for s in tl.states if s.kind == "typing" and len(graphemes(s.text)) == k)
    if cut <= 0:
        return tl

    def shift(f: int) -> int:
        return max(0, f - cut)

    states = tuple(
        State(shift(s.start), shift(s.end), s.kind, s.text, s.cursor) for s in tl.states if s.end > cut
    )
    keyboard = tuple(
        KeySegment(shift(g.start), shift(g.end), g.k0 if g.start >= cut else _segment_k(g, cut), g.k1)
        for g in tl.keyboard if g.end > cut
    )
    return replace(
        tl, total_frames=tl.total_frames - cut, states=states, keyboard=keyboard,
        submit_frame=shift(tl.submit_frame), verdict_frame=shift(tl.verdict_frame),
    )
