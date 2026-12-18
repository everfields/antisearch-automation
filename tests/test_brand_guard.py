"""TikTok brand guard (2026-10-26): a brand verdict with no allowlisted handle is skipped, never posted untagged."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from antisearch_mill.ledger import Job
from antisearch_mill.publisher.brand_guard import brand_reason, brand_tag_blocked, is_tiktok_brand_caption, load_brands
from antisearch_mill.publisher.guard import PostRow
from antisearch_mill.publisher.tags import allowlisted, load_allowlist
from conftest import ROOT
from test_tags import BUFFER_ENV, ON, _live

ET = ZoneInfo("America/New_York")
ALLOW = load_allowlist(ROOT / "queue" / "tags" / "allowlist.json")
BRANDS = load_brands(ROOT / "queue" / "tags" / "brands.txt")

# Real TikTok verdicts (posts.csv, publisher-state, to 2026-10-25) that are not brands: they must post.
NON_BRAND = [
    "almendras", "house cat", "new york city", "coast redwood", "1990s", "your current age", "omnipotence",
    "bocadillo de jamón ibérico de bellota", "shorts, camiseta y zapatillas cómodas", "conjunto negro monocromático",
    "escapada a la montaña", "cena con amigos", "mallorca", "sips, barcelona", "bar néstor", "warm summer rain",
    "mediterranean sea", "mount everest from gokyo ri", "eggs benedict", "sushi omakase", "deep sleep", "campfire",
    "quevedo: bzrp music sessions, vol. 52", "la tortura — shakira y alejandro sanz", "álbum de fotos familiar personalizado",
    "road trip por los parques nacionales", "a kept promise", "why?", "e", "september", "columbia", "japan", "bali",
]
# Real brand verdicts that went out (or would go out) with no handle.
UNTAGGED_BRANDS = [
    "la roche-posay uvmune 400 invisible fluid spf50+", "medik8 intelligent retinol 10tr", "lancôme lash idôle",
    "oribe gold lust repair & restore conditioner", "ghd chronos", "3m aura 9210+ n95", "bioderma sensibio h2o",
    "henson al13", "mason pearson popular mixture", "latisse", "sk-ii facial treatment mask",
    "st. tropez self tan express bronzing mousse", "mountain valley spring water", "oral-b io series 10",
    "tweezerman slant tweezer", "janji 5\" afo middle short", "roberta’s famous original",
    "anker maggo 3-in-1 wireless charging station",
]


def test_non_brand_verdicts_are_never_flagged():
    for v in NON_BRAND:
        assert brand_reason(v, BRANDS, ALLOW) is None, (v, brand_reason(v, BRANDS, ALLOW))


def test_brand_verdicts_are_flagged_even_off_the_lexicon():
    for v in UNTAGGED_BRANDS:
        assert brand_reason(v, BRANDS, ALLOW), v
    # Unknown product-shaped verdicts are not skipped; only a recognized brand is.
    assert brand_reason("acme ultra glow 2x serum") is None
    assert brand_reason("glowco spf50+") is None
    assert brand_reason("marca crema hidratante intensa") is None
    assert brand_reason("severance") is None and brand_reason("deep focus") is None


def test_the_la_roche_posay_miss_now_tags():
    day = datetime(2026, 10, 26).date()
    tag = allowlisted("la roche-posay anthelios uvmune 400 spf50+", "tiktok", ALLOW, day)
    assert tag.handle == "@larocheposay", tag.reason
    for verdict, handle in [("aquaphor lip repair", "@aquaphor"), ("armani luminous silk foundation", "@armanibeauty"),
                            ("bleu de chanel parfum", "@chanelofficial"), ("laneige cream skin cerapeptide toner", "@laneige_us"),
                            ("l’occitane shea butter hand cream", "@loccitane"), ("dove advanced care", "@dove"),
                            ("clarins lip comfort oil", "@clarinsusa"), ("oribe gold lust repair & restore conditioner", "@oribe")]:
        assert allowlisted(verdict, "tiktok", ALLOW, day).handle == handle, verdict
    assert allowlisted("a white dove", "tiktok", ALLOW, day).handle == ""


def test_live_run_skips_untagged_brand_and_posts_the_next_input(tmp_path):
    now = datetime(2026, 9, 28, 13, 10, tzinfo=ET)
    jobs = [Job("p-mascara", "mascara", ("tiktok",), notes="pool:vertical"),
            Job("p-animal", "animal to be", ("tiktok",), notes="pool:concept")]
    verdicts = {"p-mascara": "medik8 intelligent retinol 10tr", "p-animal": "house cat"}
    out, creates, _log = _live(tmp_path, jobs, {**BUFFER_ENV, **ON}, now, verdicts)
    assert [(o.job_id, o.status) for o in out] == [("p-mascara", "skipped_brand_untagged"), ("p-animal", "published")]
    assert [c["text"] for c in creates] == ["animal to be → house cat"]


def test_live_run_brand_with_handle_still_posts_and_breaker_turns_guard_off(tmp_path):
    now = datetime(2026, 9, 28, 13, 10, tzinfo=ET)
    jobs = [Job("p-mascara", "mascara", ("tiktok",), notes="pool:vertical")]
    out, creates, _ = _live(tmp_path / "a", jobs, {**BUFFER_ENV, **ON, "PUBLISHER_TIKTOK_BRAND_GUARD": "off"}, now,
                            {"p-mascara": "medik8 intelligent retinol 10tr"})
    assert out[0].status == "published" and creates[0]["text"] == "mascara → medik8 intelligent retinol 10tr"


def test_unknown_product_shape_is_not_skipped_a_named_brand_is_tagged():
    """2026-11-29: detection is by brand name/alias, not product nouns.
    'nike metcon 10' tags Nike; an unknown 'acme cream contour stick' is not skipped."""
    from datetime import date
    assert brand_reason("makeup by mario softsculpt shaping stick", BRANDS, ALLOW)
    assert brand_reason("acme cream contour stick") is None
    tag = allowlisted("makeup by mario softsculpt shaping stick", "tiktok", ALLOW, date(2026, 11, 12))
    assert tag.handle == "@makeupbymario", tag.reason


def test_2026_11_29_refill_tags_and_nike_is_tagged_by_name():
    """A verdict that names an allowlisted brand is tagged, even with no product noun.
    A recognized brand with no confirmed handle is still skipped."""
    from datetime import date
    day = date(2026, 11, 29)
    for verdict, handle in [
        ("tweezerman slant tweezer", "@tweezerman_na"),
        ("ghd chronos", "@ghdofficial"),
        ("lancôme lash idôle", "@lancome.official"),
        ("patagonia r1 air full-zip hoody", "@patagonia"),
        ("origins clear improvement active charcoal mask", "@origins"),
        ("spindrift raspberry lime", "@drinkspindrift"),
        ("clif bar chocolate chip", "@clifbar"),
        ("ninja air fryer pro xl af181", "@ninjakitchen"),
        ("jeni’s brown butter almond brittle", "@jenisicecreams"),
        ("vitamix ascent x5", "@vitamix"),
        ("nike metcon 10", "@nike"),
        ("adidas stan smith", "@adidas"),
        ("lululemon align high-rise pant", "@lululemon"),
        ("bobbi brown vitamin enriched face base", "@bobbibrowncosmetics"),
    ]:
        tag = allowlisted(verdict, "tiktok", ALLOW, day)
        assert tag.handle == handle, (verdict, tag.reason)
    assert brand_reason("anker maggo 3-in-1 wireless charging station", BRANDS, ALLOW)
    assert allowlisted("anker maggo 3-in-1 wireless charging station", "tiktok", ALLOW, day).handle == ""


def test_caption_arrow_handle_is_a_brand_tag():
    assert is_tiktok_brand_caption("protein powder → @optimumnutrition_us")
    assert not is_tiktok_brand_caption("luck → serendipity")
    assert not is_tiktok_brand_caption("friendship → trust")


def test_brand_tag_blocked_is_always_closed():
    """Carlos, 2026-12-18: no new brand posts at all (was one a week, 168h, from 2026-12-09)."""
    now = datetime(2026, 12, 18, 20, 30, tzinfo=ET)
    rows = [{"network": "tiktok", "status": "published", "at": "2026-12-02T19:18:00+01:00",
             "caption": "protein powder → @optimumnutrition_us"}]
    assert brand_tag_blocked(rows, now)
    assert brand_tag_blocked([], now)  # even with no brand post ever
    assert brand_tag_blocked(rows, now, {"PUBLISHER_TIKTOK_BRAND_GAP_HOURS": "0"})  # the old override cannot reopen
    assert brand_tag_blocked(rows, datetime(2027, 6, 1, 12, 0, tzinfo=ET))


def test_live_run_skips_tagged_brand_within_168h_and_posts_the_next_input(tmp_path):
    """Carlos, 2026-12-09: at most one tagged brand every 168 hours (72h from 2026-12-03); the input is not consumed."""
    now = datetime(2026, 9, 28, 13, 10, tzinfo=ET)
    (tmp_path / "state").mkdir()
    from antisearch_mill.publisher.guard import PostLog
    PostLog(tmp_path / "state" / "posts.csv").append(PostRow(
        "p-prior", "tiktok", "published", at=(now - timedelta(hours=1)).isoformat(timespec="seconds"),
        category="dry shampoo", caption="dry shampoo → @k18hair",
    ))
    jobs = [Job("p-mask", "hair mask", ("tiktok",), notes="pool:vertical"),
            Job("p-invention", "invention", ("tiktok",), notes="pool:concept")]
    out, creates, _log = _live(tmp_path, jobs, {**BUFFER_ENV, **ON}, now,
                               {"p-mask": "k18", "p-invention": "the wheel"})
    assert [(o.job_id, o.status) for o in out] == [("p-mask", "skipped_brand_gap"), ("p-invention", "published")]
    assert [c["text"] for c in creates] == ["invention → the wheel"]


def test_live_run_never_tags_a_brand_even_long_after_the_last_one(tmp_path):
    now = datetime(2026, 9, 30, 13, 10, tzinfo=ET)
    (tmp_path / "state").mkdir()
    from antisearch_mill.publisher.guard import PostLog
    PostLog(tmp_path / "state" / "posts.csv").append(PostRow(
        "p-prior", "tiktok", "published", at=(now - timedelta(hours=169)).isoformat(timespec="seconds"),
        category="dry shampoo", caption="dry shampoo → @k18hair",
    ))
    jobs = [Job("p-mask", "hair mask", ("tiktok",), notes="pool:vertical"),
            Job("p-century", "century", ("tiktok",), notes="pool:concept")]
    out, creates, _log = _live(tmp_path, jobs, {**BUFFER_ENV, **ON}, now, {"p-mask": "k18", "p-century": "the 1990s"})
    assert [(o.job_id, o.status) for o in out] == [("p-mask", "skipped_brand_gap"), ("p-century", "published")]
    assert [c["text"] for c in creates] == ["century → the 1990s"]


def test_2026_12_untagged_brand_leaks_are_now_flagged():
    """Dec 2-10: brand verdicts the guard did not recognize went out untagged on TikTok."""
    for v in ["pic’s smooth peanut butter", "motor city pizza co. double pepperoni", "toyota corolla hybrid",
              "philips luma gen2", "waffle house", "toyota land cruiser", "philips norelco bodygroom 7000"]:
        assert brand_reason(v, BRANDS, ALLOW), v
    # Nearby conceptual verdicts stay postable.
    for v in ["san diego county fair", "acadia national park", "comfort food", "breakfast in bed",
              "rent-controlled one-bedroom near work", "detroit, motor city"]:
        assert brand_reason(v, BRANDS, ALLOW) is None, v
