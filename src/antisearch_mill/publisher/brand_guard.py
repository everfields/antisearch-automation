"""TikTok brand guard (founder rule, 2026-10-23; guard added 2026-10-26).

Every TikTok post whose verdict is a brand carries the brand's @handle. Detection is by
brand name or alias in the verdict (founder, 2026-11-29): "nike metcon 10" is Nike, a
product line maps to its parent brand. There is no product-noun requirement.

If the matched brand has a confirmed official TikTok handle on the allowlist
(`queue/tags/allowlist.json`), the post is tagged `<input> → @handle`. If the brand is
recognized but has no usable handle (a stale or unverified allowlist entry, or a name
only in `queue/tags/brands.txt`), the input is skipped (`skipped_brand_untagged`) and
waits until a verified official handle is added. Unknown verdicts that name no
recognized brand post untagged; they are not skipped on product-noun or model-token
shape alone.

A tagged brand post is at most one every 72 hours (founder, 2026-12-02 48h; 2026-12-03 72h): if the
verdict would be tagged and a TikTok post with `→ @handle` went out (or is
scheduled) within that window, the input is skipped (`skipped_brand_gap`) and
retried after the window, so a conceptual or generic input can fill the slot.
`PUBLISHER_TIKTOK_BRAND_GAP_HOURS` overrides the window; 0 turns the cap off.

Applies only while TikTok tagging is on (`PUBLISHER_TAG_NETWORKS` includes tiktok);
`PUBLISHER_TIKTOK_BRAND_GUARD=off` is the breaker.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
import unicodedata
from pathlib import Path
from typing import Mapping

DEFAULT_BRANDS = "queue/tags/brands.txt"


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", " ".join(text.strip().lower().split()))
    return "".join(c for c in t if not unicodedata.combining(c)).replace("\u2019", "'")


def load_brands(path: str | Path = DEFAULT_BRANDS) -> list[str]:
    p = Path(path)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(_fold(line))
    return out


def allowlist_brands(allowlist: Mapping[str, dict] | None) -> list[str]:
    """Names and aliases of allowlist brands that have a TikTok block (usable or not) or no network
    block at all; a celebrity (`person`/`group`) counts like a brand. Entries with only an Instagram/X block (japan, bali, kagi...) are left out."""
    out: list[str] = []
    for name, entry in (allowlist or {}).items():
        if not isinstance(entry, dict) or entry.get("kind") not in ("brand", "product", "company", "person", "group"):
            continue
        if entry.get("tiktok") or not any(entry.get(n) for n in ("instagram", "x", "tiktok")):
            out += [_fold(name), *(_fold(a) for a in entry.get("aliases", []))]
    return [n for n in out if len(n) >= 3]


def brand_reason(verdict: str, brands: list[str] | None = None,
                 allowlist: Mapping[str, dict] | None = None) -> str | None:
    """Why this verdict names a recognized brand with no usable TikTok handle, or None."""
    v = _fold(verdict)
    if not v:
        return None
    # Longest match first so "giorgio armani" wins over a shorter alias clash.
    known = sorted(set(allowlist_brands(allowlist)), key=len, reverse=True)
    for b in known:
        if re.search(rf"(?<![a-z0-9]){re.escape(b)}(?![a-z0-9])", v):
            return f"allowlisted brand {b!r} without a usable TikTok handle"
    for b in sorted((brands or []), key=len, reverse=True):
        if b and re.search(rf"(?<![a-z0-9]){re.escape(b)}(?![a-z0-9])", v):
            return f"known brand {b!r} (queue/tags/brands.txt)"
    return None


def guard_enabled(env: Mapping[str, str]) -> bool:
    return (env.get("PUBLISHER_TIKTOK_BRAND_GUARD") or "on").strip().lower() not in ("off", "0", "false", "none")


BRAND_TAG_GAP_HOURS = 168  # Carlos 2026-12-09: brands residual, about one a week (72h from 2026-12-03)
_COUNTED_BRAND = frozenset({"published", "scheduled", "drafted", "pending"})


def is_tiktok_brand_caption(caption: str) -> bool:
    """True when the TikTok caption tags an @handle (`input → @handle`)."""
    cap = (caption or "").strip()
    if "→" not in cap:
        return False
    return cap.split("→", 1)[1].strip().startswith("@")


def brand_gap_hours(env: Mapping[str, str] | None = None) -> int:
    raw = ((env or {}).get("PUBLISHER_TIKTOK_BRAND_GAP_HOURS") or str(BRAND_TAG_GAP_HOURS)).strip()
    try:
        n = int(raw)
    except ValueError:
        n = BRAND_TAG_GAP_HOURS
    return max(0, n)


def last_tiktok_brand_tag_at(rows: list[Mapping[str, str]]) -> datetime | None:
    """When the latest counted TikTok brand-tagged post went (or will go) out, or None."""
    latest: datetime | None = None
    for row in rows:
        if (row.get("network") or "") != "tiktok" or (row.get("status") or "") not in _COUNTED_BRAND:
            continue
        if not is_tiktok_brand_caption(row.get("caption") or ""):
            continue
        raw = (row.get("due_at") or "").strip() or (row.get("at") or "").strip()
        if not raw:
            continue
        try:
            at = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if latest is None or at > latest:
            latest = at
    return latest


def brand_tag_blocked(rows: list[Mapping[str, str]], now: datetime,
                      env: Mapping[str, str] | None = None) -> str | None:
    """Why a new tagged-brand TikTok post must wait, or None if the cap is open."""
    hours = brand_gap_hours(env)
    if hours <= 0:
        return None
    last = last_tiktok_brand_tag_at(rows)
    if last is None:
        return None
    if last.tzinfo is None:
        last = last.replace(tzinfo=now.tzinfo or timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=last.tzinfo or timezone.utc)
    if now - last < timedelta(hours=hours):
        until = last + timedelta(hours=hours)
        return (f"a tagged brand went out at {last.isoformat(timespec='minutes')}; "
                f"next after {until.isoformat(timespec='minutes')}")
    return None

