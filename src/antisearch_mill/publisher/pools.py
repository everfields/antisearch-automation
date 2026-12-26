"""Queue fill: explicit queue rows first, then inputs drawn from curated pools.

`queue/pools/<network>.txt` holds the network's vertical inputs; `queue/pools/unowned.txt`
holds the unowned words, shared by all networks. One bare input per line; `# ...`
comments; a line ending in ` | @?` holds that row for a tag after its honest run.
A line ending in ` | rotate` goes to the network's rotating slot: when a pool has any,
they fill the one-in-UNOWNED_EVERY slot instead of the shared unowned words.

Rules:
- a pool input whose last attempt failed and will not be retried (anything but a
  Pages timeout within its retries) is dropped from the candidates, so it cannot
  occupy the few seats drawn per run and starve the inputs behind it.
- an input is used once, anywhere: one honest run per input, one clip per network.
  Anything already frozen in verdicts.csv or claimed earlier in this run is skipped
  (a frozen input whose post failed on this same network stays retryable). A verdict
  frozen ahead of time for an input in this network's own pool (never posted, not
  `no`) is posted as frozen: that is its one honest run, not a second ask.
- rhythm per network: the first post ever is an unowned word, then one in every
  UNOWNED_EVERY posts; if one pool is dry the other fills the slot.
- TikTok draws conceptual inputs (`tiktok_concept.txt`, `tiktok_es_concept.txt`) and
  unowned words only. The product/brand vertical (`tiktok.txt`, `tiktok_es.txt`) is never
  drawn on TikTok: no new brand posts (Carlos, 2026-12-18; brands were residual, about one
  a week, from 2026-12-09). Other networks keep their own vertical pools.
- TikTok Spanish (queue/pools/tiktok_es.txt) is chosen by slot, not by count: Spanish
  candidates are listed after the English ones and only go out on a Spanish slot
  (guard.slot_language). Spanish is off by default since 2026-12-09 (Carlos: TikTok in
  English only); PUBLISHER_TIKTOK_ES_EVERY set to a non-zero value turns it back on.
- humans (CoS, Soul) curate the pools; nobody curates verdicts.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Mapping

from ..emoji import slug_for_category
from ..ledger import Job
from ..oracle import normalize_category
from .celeb import enabled as celeb_enabled
from .guard import DONE, FAILED, HOLD_FOR_TAG, PostLog
from .verdicts import VerdictStore

UNOWNED = "unowned"
UNOWNED_EVERY = 4
POOL_NOTE = "pool"
ROTATE = "rotate"
TIKTOK_ES_POOL = "tiktok_es"
TIKTOK_CONCEPT_POOL = "tiktok_concept"
TIKTOK_ES_CONCEPT_POOL = "tiktok_es_concept"
TIKTOK_CELEB_POOL = "tiktok_celeb"  # celebrity lane (publisher/celeb.py)
TIKTOK_ES_CELEB_POOL = "tiktok_es_celeb"
TIKTOK_DEBATE_POOL = "tiktok_debate"  # debate lane (publisher/debate.py)
CONCEPT_EVERY = 3  # kept for docs/tests; TikTok now prefers the concept pool (founder, 2026-12-02)
ES_JOB_PREFIX = "es-"
# Carlos, 2026-12-09: TikTok publishes in English only. Spanish is off unless
# PUBLISHER_TIKTOK_ES_EVERY is set to a non-zero value.
TIKTOK_ES_DEFAULT = "0"


def tiktok_es_every(env: Mapping[str, str]) -> int:
    """`PUBLISHER_TIKTOK_ES_EVERY`: 0 turns Spanish TikTok off (the kill switch). Any other
    value leaves it on; which posts are Spanish is decided by slot (guard.slot_language)."""
    raw = (env.get("PUBLISHER_TIKTOK_ES_EVERY") or TIKTOK_ES_DEFAULT).strip()
    try:
        n = int(raw)
    except ValueError:
        n = int(TIKTOK_ES_DEFAULT)
    return max(0, n)


def tiktok_es_enabled(env: Mapping[str, str]) -> bool:
    return tiktok_es_every(env) > 0


def job_language(job: Job) -> str:
    """`es` when the job id marks a Spanish pool draw; else `en`."""
    if job.id.startswith(ES_JOB_PREFIX) or job.id.startswith("tt-es-"):
        return "es"
    return "en"


def _lines(path: Path) -> list[tuple[str, str]]:
    """[(bare input, flag)] in file order, de-duplicated."""
    if not path.is_file():
        return []
    out, seen = [], set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        text, _, flag = line.partition("|")
        category = normalize_category(text)
        if not category or category in seen:
            continue
        seen.add(category)
        out.append((category, flag.strip()))
    return out


def read_pool(path: Path) -> list[tuple[str, str]]:
    """[(bare input, caption)] in file order, de-duplicated. Rotating lines are not in it."""
    return [(c, HOLD_FOR_TAG if f == HOLD_FOR_TAG else "") for c, f in _lines(path) if f != ROTATE]


def read_rotation(path: Path) -> list[tuple[str, str]]:
    """[(bare input, "")] for the ` | rotate` lines, in file order."""
    return [(c, "") for c, f in _lines(path) if f == ROTATE]


def pool_id(category: str, *, lang: str = "") -> str:
    slug = slug_for_category(category, max_len=60)
    return f"{ES_JOB_PREFIX}{slug}" if lang == "es" else f"p-{slug}"


def pool_networks(pools_dir: Path) -> list[str]:
    return sorted(p.stem for p in pools_dir.glob("*.txt") if p.stem not in (UNOWNED, TIKTOK_ES_POOL, TIKTOK_CELEB_POOL, TIKTOK_ES_CELEB_POOL,
                                                                       TIKTOK_DEBATE_POOL))


def spanish_pool_inputs(pools_dir: Path | None = None) -> frozenset[str]:
    """Bare inputs in queue/pools/tiktok_es.txt; the only Spanish allowed under PUBLISHER_LANGUAGE=en."""
    root = pools_dir or Path(__file__).resolve().parents[3] / "queue" / "pools"
    return frozenset(c for c, _ in read_pool(root / f"{TIKTOK_ES_POOL}.txt")) | frozenset(
        c for c, _ in read_pool(root / f"{TIKTOK_ES_CONCEPT_POOL}.txt")) | frozenset(
        c for c, _ in read_pool(root / f"{TIKTOK_ES_CELEB_POOL}.txt"))


GRID_ROW = 3  # an Instagram profile grid row


def cluster_enabled(network: str, env: Mapping[str, str]) -> bool:
    """`PUBLISHER_IG_CLUSTER=on` (proposal, 2026-09-29; off by default): Instagram peers in adjacent slots."""
    return network == "instagram" and (env.get("PUBLISHER_IG_CLUSTER") or "").strip().lower() in ("on", "1", "true")


def family(category: str) -> str:
    """What an input ranks, by fixed rules: the last word before its first place or qualifier
    ('restaurant in madrid' -> 'restaurant', 'cocktail bar in new york' -> 'bar', 'hotel' -> 'hotel')."""
    words = category.split()
    head = next((k for k, w in enumerate(words) if k > 0 and w in FAMILY_BREAKS), len(words))
    return words[head - 1] if head else category


FAMILY_BREAKS = frozenset("in for of from with to on at near by".split())


def clustered(inputs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The pool with each family's inputs together, families in the order they first appear."""
    groups: dict[str, list[tuple[str, str]]] = {}
    for item in inputs:
        groups.setdefault(family(item[0]), []).append(item)
    return [item for items in groups.values() for item in items]


def pool_jobs(network: str, pools_dir: Path, log: PostLog, store: VerdictStore, claimed: set[str],
              count: int, env: Mapping[str, str] | None = None) -> list[Job]:
    """Up to `count` next jobs for `network`; adds the chosen inputs to `claimed`.

    With `PUBLISHER_IG_CLUSTER=on`, Instagram draws each family's inputs together, and the unowned
    words come three at a time (one block in every UNOWNED_EVERY, the same share), so peers sit in
    adjacent grid tiles: restaurants next to restaurants."""
    cluster = cluster_enabled(network, env or {})
    latest = log.latest_by_job()
    frozen = store.categories()
    en_file = pools_dir / f"{network}.txt"
    es_file = pools_dir / f"{TIKTOK_ES_POOL}.txt"
    celeb_en_file = pools_dir / f"{TIKTOK_CELEB_POOL}.txt"
    celeb_es_file = pools_dir / f"{TIKTOK_ES_CELEB_POOL}.txt"
    own_en = {c for c, f in _lines(en_file) if f != HOLD_FOR_TAG}
    own_es = {c for c, f in _lines(es_file) if f != HOLD_FOR_TAG} if network == "tiktok" else set()
    if network == "tiktok":  # a celebrity verdict frozen ahead of time posts as frozen, never re-asked
        own_en |= {c for c, f in _lines(celeb_en_file) if f != HOLD_FOR_TAG}
        own_es |= {c for c, f in _lines(celeb_es_file) if f != HOLD_FOR_TAG}
        own_en |= {c for c, f in _lines(pools_dir / f"{TIKTOK_DEBATE_POOL}.txt") if f != HOLD_FOR_TAG}
    posted_inputs = log.used_inputs()
    from .run import retryable  # run imports POOL_NOTE from here: import lazily
    spanish_on = network == "tiktok" and tiktok_es_enabled(env or {})

    def usable(category: str, *, lang: str = "") -> bool:
        if category in claimed:
            return False
        prior = latest.get(pool_id(category, lang=lang))
        if prior is not None:
            if prior["status"] == FAILED and not retryable(log, prior["job_id"], prior):
                # A failure the runner will never retry (skipped_failed_before) must not keep a
                # candidate seat: 5 such TikTok jobs (media token 401, 2026-12-24) filled all
                # MAX_PER_NETWORK_PER_DAY seats and starved every later input until 2026-12-26.
                return False
            return prior["network"] == network and prior["status"] not in DONE
        if category not in frozen:
            return True
        own = own_es if lang == "es" else own_en
        if category not in own or category in posted_inputs:
            return False
        verdict = store.get(category)
        return verdict is not None and verdict.verdict != "no"

    concept_en_file = pools_dir / f"{TIKTOK_CONCEPT_POOL}.txt"
    concept_es_file = pools_dir / f"{TIKTOK_ES_CONCEPT_POOL}.txt"
    vertical_en = [c for c in read_pool(en_file) if usable(c[0])]
    concept_en = ([c for c in read_pool(concept_en_file) if usable(c[0])] if network == "tiktok" else [])
    vertical_es = [c for c in read_pool(es_file) if usable(c[0], lang="es")] if spanish_on else []
    concept_es = ([c for c in read_pool(concept_es_file) if usable(c[0], lang="es")]
                  if spanish_on and network == "tiktok" else [])
    if cluster:
        vertical_en = clustered(vertical_en)
        vertical_es = clustered(vertical_es)
    rotation_lines = read_rotation(en_file)
    shared = rotation_lines or read_pool(pools_dir / f"{UNOWNED}.txt")
    unowned = [c for c in shared if usable(c[0])]
    second_kind = ROTATE if rotation_lines else UNOWNED
    posted = log.lifetime(network)
    jobs: list[Job] = []
    for k in range(count):
        n = posted + k
        vertical = vertical_en
        unowned_turn = (n // GRID_ROW) % UNOWNED_EVERY == 0 if cluster else n % UNOWNED_EVERY == 0
        if network == "tiktok":
            # Conceptual inputs and unowned words only; never the product/brand vertical
            # (Carlos, 2026-12-18: no new brand posts). When both are dry the slot stays empty.
            if unowned_turn and unowned:
                category, caption = unowned.pop(0)
                kind = second_kind
            elif concept_en:
                category, caption = concept_en.pop(0)
                kind = "concept"
            elif unowned:
                category, caption = unowned.pop(0)
                kind = second_kind
            else:
                break
        else:
            first, second = (unowned, vertical) if unowned_turn else (vertical, unowned)
            source = first if first else second
            if not source:
                break
            category, caption = source.pop(0)
            kind = second_kind if source is unowned else "vertical"
        claimed.add(category)
        jobs.append(Job(id=pool_id(category), category=category, platforms=(network,), caption=caption,
                        notes=f"{POOL_NOTE}:{kind}"))
    # Spanish candidates follow the English ones; the runner puts them first on a Spanish
    # slot (Spain-awake hours) and drops them on every other slot (run.order_by_slot_language).
    # TikTok takes the ES concept pool only; the practical ES vertical is a product pool
    # and is never drawn (Carlos, 2026-12-18: no new brand posts).
    es_jobs: list[Job] = []
    if network == "tiktok":
        for category, caption in concept_es[:count]:
            claimed.add(category)
            es_jobs.append(Job(id=pool_id(category, lang="es"), category=category, platforms=(network,),
                               caption=caption, notes=f"{POOL_NOTE}:concept;lang:es"))
        jobs.extend(es_jobs)
    else:
        for category, caption in vertical_es[:count]:
            claimed.add(category)
            jobs.append(Job(id=pool_id(category, lang="es"), category=category, platforms=(network,),
                            caption=caption, notes=f"{POOL_NOTE}:vertical;lang:es"))
    if network == "tiktok":
        if celeb_enabled(env or {}):  # paused 2026-12-19 (Carlos)
            # Celebrity lane: candidates ride at the end; run.order_celeb puts them first on the
            # day's celebrity slot and drops them on every other slot (publisher/celeb.py).
            for category, caption in [c for c in read_pool(celeb_en_file) if c[0] not in claimed and usable(c[0])][:count]:
                claimed.add(category)
                jobs.append(Job(id=pool_id(category), category=category, platforms=(network,), caption=caption,
                                notes=f"{POOL_NOTE}:celeb"))
            if spanish_on:
                for category, caption in [c for c in read_pool(celeb_es_file)
                                          if c[0] not in claimed and usable(c[0], lang="es")][:count]:
                    claimed.add(category)
                    jobs.append(Job(id=pool_id(category, lang="es"), category=category, platforms=(network,),
                                    caption=caption, notes=f"{POOL_NOTE}:celeb;lang:es"))
        # Debate lane: candidates ride at the end; run.order_debate puts them first on the
        # 16:07 English slot and drops them on every other slot (publisher/debate.py).
        for category, caption in [c for c in read_pool(pools_dir / f"{TIKTOK_DEBATE_POOL}.txt")
                                  if c[0] not in claimed and usable(c[0])][:count]:
            claimed.add(category)
            jobs.append(Job(id=pool_id(category), category=category, platforms=(network,), caption=caption,
                            notes=f"{POOL_NOTE}:debate"))
    return jobs


def runway(network: str, pools_dir: Path, store: VerdictStore, claimed: set[str] | None = None,
           log: PostLog | None = None) -> tuple[int, int]:
    """(vertical inputs left, rotating or unowned inputs left). With `log`, a verdict frozen
    ahead of time for this network's own pool still counts until it has been posted."""
    frozen = store.categories() | (claimed or set())
    own_file = pools_dir / f"{network}.txt"
    own = {c for c, f in _lines(own_file) if f != HOLD_FOR_TAG}
    posted = log.used_inputs() if log is not None else frozen

    def left(c: str) -> bool:
        return c not in frozen or (log is not None and c in own and c not in posted and c not in (claimed or set()))

    vertical = sum(1 for c, _ in read_pool(own_file) if left(c))
    second = read_rotation(own_file) or read_pool(pools_dir / f"{UNOWNED}.txt")
    unowned = sum(1 for c, _ in second if left(c))
    return vertical, unowned
