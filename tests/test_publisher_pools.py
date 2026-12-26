"""Queue fill from pools: unowned words open each wall and come back one in four; no input is ever reused."""

from pathlib import Path

import pytest

from antisearch_mill.oracle import Verdict
from antisearch_mill.publisher.guard import PostLog, PostRow
from antisearch_mill.publisher.pools import pool_id, pool_jobs, read_pool, runway
from antisearch_mill.publisher.verdicts import VerdictStore


@pytest.fixture
def pools(tmp_path) -> Path:
    d = tmp_path / "pools"
    d.mkdir()
    (d / "unowned.txt").write_text("# words\nlove\nsilence\nrain\n", encoding="utf-8")
    (d / "bluesky.txt").write_text("email client\ncode editor | @?\ndatabase\nlaptop\nvpn\n", encoding="utf-8")
    (d / "tiktok.txt").write_text("sunscreen\nmascara\n", encoding="utf-8")
    return d


@pytest.fixture
def state(tmp_path):
    return PostLog(tmp_path / "posts.csv"), VerdictStore(tmp_path / "verdicts.csv")


def freeze(store, category):
    store.put(Verdict(category, "x", "x", "live", "u", 0, 1, "2026-09-28T00:00:00+00:00"))  # after the AI fix


def test_read_pool_parses_comments_duplicates_and_tag_holds(pools):
    assert read_pool(pools / "bluesky.txt")[1] == ("code editor", "@?")
    (pools / "dup.txt").write_text("Rain\nrain  \n\n# c\n", encoding="utf-8")
    assert read_pool(pools / "dup.txt") == [("rain", "")]
    assert pool_id("restaurant in barcelona") == "p-restaurant-in-barcelona"


def test_first_post_is_unowned_then_one_in_four(pools, state):
    log, store = state
    jobs = pool_jobs("bluesky", pools, log, store, set(), 5)
    assert [j.category for j in jobs] == ["love", "email client", "code editor", "database", "silence"]
    assert [j.notes for j in jobs][:2] == ["pool:unowned", "pool:vertical"]
    assert jobs[2].caption == "@?" and all(j.platforms == ("bluesky",) for j in jobs)


def test_rhythm_continues_from_the_networks_lifetime_count(pools, state):
    log, store = state
    log.append(PostRow("q-1", "bluesky", "published"))
    jobs = pool_jobs("bluesky", pools, log, store, set(), 4)
    assert [j.notes.split(":")[1] for j in jobs] == ["vertical", "vertical", "vertical", "unowned"]


def test_unowned_words_are_shared_but_never_reused_across_networks(pools, state):
    log, store = state
    claimed: set[str] = set()
    a = pool_jobs("bluesky", pools, log, store, claimed, 5)
    b = pool_jobs("tiktok", pools, log, store, claimed, 3)
    assert b[0].category == "rain" and not {j.category for j in a} & {j.category for j in b}


def test_frozen_inputs_are_never_asked_again_unless_retrying_here(pools, state):
    log, store = state
    freeze(store, "love")
    freeze(store, "email client")
    log.append(PostRow(pool_id("email client"), "bluesky", "failed",
                       detail="PagesNotServed: media host: https://x/clips/a.mp4 not served by Pages after 14 checks"))
    jobs = pool_jobs("bluesky", pools, log, store, set(), 2)
    assert [j.category for j in jobs] == ["silence", "email client"]
    assert pool_jobs("tiktok", pools, log, store, set(), 5)[0].category == "silence"


def test_posted_inputs_drop_out_and_dry_pools_fall_back(pools, state):
    log, store = state
    for c in ("love", "silence", "rain"):
        freeze(store, c)
    jobs = pool_jobs("tiktok", pools, log, store, set(), 5)
    assert jobs == []  # Carlos, 2026-12-18: the product vertical is retired on TikTok; no fallback to it


# --- rotating slot and verdicts frozen ahead of time (X, CoS 2026-09-27) ---------------


@pytest.fixture
def xpools(pools):
    (pools / "x.txt").write_text(
        "# main\nai model\nsearch engine\nprogramming language\nphone\nsocial network\nbrowser\n"
        "invention | rotate\nsin | rotate\nidea | rotate\n", encoding="utf-8")
    return pools


def test_rotate_lines_are_their_own_list(xpools):
    from antisearch_mill.publisher.pools import read_rotation

    assert [c for c, _ in read_pool(xpools / "x.txt")][:2] == ["ai model", "search engine"]
    assert "invention" not in [c for c, _ in read_pool(xpools / "x.txt")]
    assert read_rotation(xpools / "x.txt") == [("invention", ""), ("sin", ""), ("idea", "")]
    assert read_rotation(xpools / "tiktok.txt") == []


def test_rotation_takes_one_in_four_and_the_main_line_the_other_three(xpools, state):
    log, store = state
    log.append(PostRow("p-a-feeling", "x", "published", category="a feeling"))  # X's one post so far
    jobs = pool_jobs("x", xpools, log, store, set(), 8)
    kinds = [j.notes for j in jobs]
    assert kinds == ["pool:vertical"] * 3 + ["pool:rotate"] + ["pool:vertical"] * 3 + ["pool:rotate"]
    assert [j.category for j in jobs] == ["ai model", "search engine", "programming language", "invention",
                                          "phone", "social network", "browser", "sin"]
    assert not {j.category for j in jobs} & {"love", "silence", "rain"}  # X takes no unowned words now
    assert pool_jobs("tiktok", xpools, log, store, set(), 1)[0].notes == "pool:unowned"  # others unchanged
    later = pool_jobs("x", xpools, log, store, {j.category for j in jobs}, 3)
    assert [j.category for j in later] == ["idea"]  # main line dry: the rotation fills


def test_a_verdict_frozen_ahead_for_this_pool_is_posted_not_skipped(xpools, state):
    log, store = state
    for c in ("ai model", "search engine", "invention"):
        freeze(store, c)
    store.put(Verdict("programming language", "no", "no", "live", "u", 0, 1, ""))
    freeze(store, "email client")  # frozen, but it belongs to bluesky, not x
    jobs = pool_jobs("x", xpools, log, store, set(), 4)
    assert [j.category for j in jobs] == ["invention", "ai model", "search engine", "phone"]  # "no" is skipped
    # its own pool can post it (same rule); a tag-hold row that is frozen is never re-offered
    freeze(store, "code editor")
    blue = [j.category for j in pool_jobs("bluesky", xpools, log, store, set(), 5)]
    assert "email client" in blue and "code editor" not in blue
    # posted once, anywhere: never again, even with a frozen verdict
    log.append(PostRow(pool_id("ai model"), "x", "published", category="ai model"))
    assert "ai model" not in [j.category for j in pool_jobs("x", xpools, log, store, set(), 8)]
    # a frozen input from another network's pool is still skipped there too
    assert "invention" not in [j.category for j in pool_jobs("tiktok", xpools, log, store, set(), 5)]


def test_runway_counts_verdicts_frozen_ahead_until_posted(xpools, state):
    log, store = state
    for c in ("ai model", "invention"):
        freeze(store, c)
    assert runway("x", xpools, store) == (5, 2)  # without the log, frozen means asked
    assert runway("x", xpools, store, log=log) == (6, 3)
    log.append(PostRow(pool_id("ai model"), "x", "published", category="ai model"))
    assert runway("x", xpools, store, log=log) == (5, 3)


# --- Instagram peers in adjacent slots (proposal, PUBLISHER_IG_CLUSTER=on; off by default) ------


def test_family_is_what_the_input_ranks_by_fixed_rules():
    from antisearch_mill.publisher.pools import family

    assert family("restaurant in mexico city") == family("restaurant in madrid") == "restaurant"
    assert family("cocktail bar in new york") == family("bar in london") == "bar"
    assert family("hotel") == family("hotel in bali") == "hotel"
    assert family("city for a weekend") == "city" and family("a smell") == "smell"


def test_clustered_instagram_puts_peers_side_by_side_and_unowned_words_in_whole_rows(tmp_path, state):
    log, store = state
    d = tmp_path / "ig"
    d.mkdir()
    (d / "unowned.txt").write_text("a smell\na color\na number\nlove\n", encoding="utf-8")
    (d / "instagram.txt").write_text("restaurant in paris\nhotel in tokyo\nrestaurant in madrid\nmuseum in paris\n"
                                     "hotel in paris\nrestaurant in lisbon\nhotel in bali\nmuseum in rome\n",
                                     encoding="utf-8")
    on = {"PUBLISHER_IG_CLUSTER": "on"}
    plain = [j.category for j in pool_jobs("instagram", d, log, store, set(), 9)]
    assert plain[:4] == ["a smell", "restaurant in paris", "hotel in tokyo", "restaurant in madrid"]  # today: file order
    got = [j.category for j in pool_jobs("instagram", d, log, store, set(), 11, env=on)]
    assert got == ["a smell", "a color", "a number",  # one block of unowned words = one grid row
                   "restaurant in paris", "restaurant in madrid", "restaurant in lisbon",
                   "hotel in tokyo", "hotel in paris", "hotel in bali", "museum in paris", "museum in rome"]
    (d / "tiktok.txt").write_text("sunscreen\nmascara\n", encoding="utf-8")
    tiktok = [j.category for j in pool_jobs("tiktok", d, log, store, set(), 3, env=on)]
    assert tiktok == ["a smell", "a color", "a number"]  # Carlos, 2026-12-18: TikTok never draws product rows


def test_tiktok_draws_concepts_and_unowned_never_the_product_vertical(tmp_path):
    """Carlos, 2026-12-18: no new brand posts; TikTok draws conceptual rows and unowned words only."""
    d = tmp_path / "pools"
    d.mkdir()
    (d / "unowned.txt").write_text("silence\n", encoding="utf-8")
    (d / "tiktok.txt").write_text("sunscreen\nmascara\neye cream\n", encoding="utf-8")
    (d / "tiktok_concept.txt").write_text("invention\nidea\ncentury\n", encoding="utf-8")
    log, store = PostLog(tmp_path / "posts.csv"), VerdictStore(tmp_path / "verdicts.csv")
    jobs = [j for j in pool_jobs("tiktok", d, log, store, set(), 5, env={})
            if "celeb" not in j.notes and "debate" not in j.notes]
    # unowned opens the wall, then concepts, then leftover unowned words; never a product row
    kinds = [j.notes.split(":")[1] for j in jobs]
    cats = [j.category for j in jobs]
    assert cats == ["silence", "invention", "idea", "century"]
    assert kinds == ["unowned", "concept", "concept", "concept"]

    log.append(PostRow("p-prior", "tiktok", "published", at="2026-12-02T19:18:00+00:00",
                       category="protein powder", caption="protein powder → @optimumnutrition_us"))
    later = [j for j in pool_jobs("tiktok", d, log, store, set(), 4, env={})
             if "celeb" not in j.notes and "debate" not in j.notes]
    assert "vertical" not in [j.notes.split(":")[1] for j in later]
    assert [j.category for j in later] == ["invention", "idea", "century", "silence"]


def test_tiktok_spanish_never_draws_the_product_vertical(tmp_path):
    d = tmp_path / "pools"
    d.mkdir()
    (d / "tiktok.txt").write_text("", encoding="utf-8")
    (d / "tiktok_es.txt").write_text("crema de manos\nchampu seco\n", encoding="utf-8")
    (d / "tiktok_es_concept.txt").write_text("olor a lluvia\n", encoding="utf-8")
    log, store = PostLog(tmp_path / "posts.csv"), VerdictStore(tmp_path / "verdicts.csv")
    jobs = pool_jobs("tiktok", d, log, store, set(), 5, env={"PUBLISHER_TIKTOK_ES_EVERY": "3"})
    es = [j.category for j in jobs if j.notes.endswith("lang:es")]
    assert es == ["olor a lluvia"]


def test_failures_that_will_not_be_retried_do_not_starve_later_inputs(pools, state):
    """2026-12-24..26: five TikTok pool jobs failed with a media-token 401 and kept their seats,
    so every run drew only them (skipped_failed_before) and no later input was ever tried."""
    log, store = state
    (pools / "tiktok_concept.txt").write_text(
        "voice message from mom\nleftovers the next day\nslow morning\nsunday dinner\n", encoding="utf-8")
    for c in ("voice message from mom", "leftovers the next day"):
        freeze(store, c)
        log.append(PostRow(pool_id(c), "tiktok", "failed", category=c,
                           detail='HttpError: GET https://api.github.com/repos/x/contents/clips/a.mp4 -> 401: Bad credentials'))
    jobs = pool_jobs("tiktok", pools, log, store, set(), 2)
    assert [j.category for j in jobs if j.notes == "pool:concept"] == ["slow morning"]
    assert not {j.category for j in jobs} & {"voice message from mom", "leftovers the next day"}


def test_media_token_401_is_detected_before_any_input_is_consumed():
    from antisearch_mill.publish.http import HttpResponse, RecordingTransport
    from antisearch_mill.publisher.media_host import credentials_rejected

    env = {"PUBLISHER_MEDIA_REPO": "everfields/antisearch-clips", "PUBLISHER_MEDIA_TOKEN": "t"}
    bad = RecordingTransport(lambda req: HttpResponse.of_json(401, {"message": "Bad credentials"}))
    assert credentials_rejected(bad, env)
    ok = RecordingTransport(lambda req: HttpResponse.of_json(200, {"full_name": "everfields/antisearch-clips"}))
    assert not credentials_rejected(ok, env)
    assert not credentials_rejected(ok, {})  # no media host configured: nothing to probe
