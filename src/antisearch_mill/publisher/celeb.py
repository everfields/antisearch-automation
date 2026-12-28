"""TikTok celebrity lane (founder, Carlos, 2026-10-26).

Reverse-engineered inputs: bare inputs (no superlative, never the person's name) whose real
oracle verdict, in a one-call dry run, was a mega account (a person, group or entity with a
verified official TikTok). The lane posts them so the caption can tag that account, exactly
like a brand: `<input> → @handle` (the handle replaces the verdict, 2026-10-29).

- Pools: `queue/pools/tiktok_celeb.txt` (English) and `queue/pools/tiktok_es_celeb.txt` (Spanish).
- One celebrity post a day, about 1 in 5 TikTok posts. The slot rotates by posting day over the
  non-trend slots: 16:07 en, 13:07 es, 00:07 en (slot indexes 1, 0, 3). The trend slots (20:07 es,
  05:07 en) are untouched, and the language of every slot is unchanged (3 English + 2 Spanish).
- The lane waits for the midtype creative test (PR #68): it starts at PUBLISHER_TT_CELEB_START
  (default 2026-10-29) and only once the midtype window is complete, so no celebrity input ever
  sits in a midtype comparison slot while the test runs.
- The publisher asks the oracle again at post time (one honest run, then frozen). If that verdict
  has no allowlisted TikTok handle, the celebrity input is skipped (`skipped_celeb_untagged`),
  never posted untagged; the brand guard still covers brand-looking verdicts.
- PAUSED 2026-12-19 (Carlos, until further notice): the lane is off by default.
  `PUBLISHER_TT_CELEB=on` would bring it back; published posts stay up.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Iterable, Mapping

from . import midtype

CELEB_NOTE = "pool:celeb"
CELEB_SLOT_CYCLE = (1, 0, 3)
DEFAULT_START = date(2026, 10, 29)
# One-off early turns (founder, Carlos, 2026-10-28 00:01 Madrid: "Let's try some famous people
# tonight in US", "uno o dos"): posting day -> slot indexes whose regular input is replaced by a
# celebrity input, regardless of the start date and the midtype window. Slot 3 is the 00:07 en
# slot and slot 4 the 05:07 en slot. Posting day 2026-10-27 never posted one (00:07 went before the
# merge, 05:07 never ran), so it moves to posting day 2026-10-28: 00:07 and 05:07 Madrid on Oct 29
# (19:07 and 00:07 New York). Only the input changes; the midtype creative of each slot is unchanged.
FORCED_TURNS: dict[date, tuple[int, ...]] = {date(2026, 10, 28): (3, 4)}


def enabled(env: Mapping[str, str]) -> bool:
    # Carlos, 2026-12-19: celebrity lane paused until further notice (off unless explicitly on).
    return (env.get("PUBLISHER_TT_CELEB") or "off").strip().lower() in ("on", "1", "true", "yes")


def start(env: Mapping[str, str]) -> date:
    raw = (env.get("PUBLISHER_TT_CELEB_START") or "").strip()
    return date.fromisoformat(raw) if raw else DEFAULT_START


def is_celeb(notes: str) -> bool:
    return (notes or "").startswith(CELEB_NOTE)


def midtype_done(env: Mapping[str, str], rows: Iterable[Mapping[str, str]]) -> bool:
    return not midtype.enabled(env) or midtype.midtype_posts(rows) >= midtype.window(env)


def celeb_slot(day: date, env: Mapping[str, str]) -> int | None:
    """The slot index that carries today's celebrity input, or None before the lane starts."""
    offset = (day - start(env)).days
    if offset < 0:
        return None
    return CELEB_SLOT_CYCLE[offset % len(CELEB_SLOT_CYCLE)]


def is_celeb_turn(day: date, slot_index: int, env: Mapping[str, str], rows: Iterable[Mapping[str, str]]) -> bool:
    if not enabled(env):
        return False
    if slot_index in FORCED_TURNS.get(day, ()):
        return True
    slot = celeb_slot(day, env)
    return slot is not None and slot == slot_index and midtype_done(env, list(rows))


def order_celeb(jobs: list, turn: bool) -> list:
    """On the celebrity slot, celebrity jobs go first (in their slot-language order); elsewhere they are dropped."""
    celeb = [j for j in jobs if tuple(j.platforms) == ("tiktok",) and is_celeb(j.notes)]
    if not celeb:
        return jobs
    rest = [j for j in jobs if j not in celeb]
    if not turn:
        return rest
    first = next((i for i, j in enumerate(rest) if tuple(j.platforms) == ("tiktok",)), len(rest))
    return rest[:first] + celeb + rest[first:]


# Verdict-level celebrity check (leak of 2026-12-26 20:18 Madrid: the conceptual input
# "a song stuck in your head" got the live verdict "can't get you out of my head – kylie minogue"
# and posted, because pausing the lane only stopped drawing celebrity-pool inputs and the brand
# guard only knows allowlisted people). While the lane is paused, a TikTok verdict that names a
# celebrity is skipped (`skipped_celeb_verdict`) before publish, whatever pool the input came from.
# Two signals, neither tied to one verdict:
# - an allowlisted public figure (`person`/`group`) named as whole words in the verdict;
# - a work credit, "<work> – <artist>" (spaced en/em dash or hyphen), the oracle's usual shape for
#   a song, album or book verdict. Brands and places credited this way are skipped too: TikTok
#   posts no brand posts since 2026-12-18.
_WORK_CREDIT = re.compile(r"\s[\u2013\u2014-]\s+\S")


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", " ".join((text or "").strip().lower().split()))
    return "".join(c for c in t if not unicodedata.combining(c)).replace("\u2019", "'")


def celebrity_verdict_reason(verdict: str, allowlist: Mapping[str, dict] | None = None) -> str | None:
    """Why this verdict names a celebrity, or None."""
    v = _fold(verdict)
    if not v:
        return None
    for name, entry in (allowlist or {}).items():
        if not isinstance(entry, dict) or entry.get("kind") not in ("person", "group"):
            continue
        for n in [_fold(name), *(_fold(a) for a in entry.get("aliases", []) or [])]:
            if len(n) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(n)}(?![a-z0-9])", v):
                return f"names the public figure {n!r}"
    if _WORK_CREDIT.search(" ".join(verdict.strip().split())):
        return "a work credit ('<work> – <artist>') that names its artist or author"
    return None
