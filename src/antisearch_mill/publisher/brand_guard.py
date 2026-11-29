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

Applies only while TikTok tagging is on (`PUBLISHER_TAG_NETWORKS` includes tiktok);
`PUBLISHER_TIKTOK_BRAND_GUARD=off` is the breaker.
"""

from __future__ import annotations

import re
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
