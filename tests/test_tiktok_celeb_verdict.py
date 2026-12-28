"""Celebrity lane paused (Carlos, 2026-12-19): a TikTok verdict that names a celebrity is skipped
before publish, even when the input came from the conceptual pool.

Leak: 2026-12-26 20:18 Madrid, conceptual input `a song stuck in your head` posted the live verdict
`can't get you out of my head – kylie minogue`."""

from datetime import datetime
from zoneinfo import ZoneInfo

from antisearch_mill.ledger import Job
from antisearch_mill.publisher.celeb import celebrity_verdict_reason
from antisearch_mill.publisher.tags import load_allowlist
from conftest import ROOT
from test_tags import BUFFER_ENV, ON, _live

ET = ZoneInfo("America/New_York")
ALLOW = load_allowlist(ROOT / "queue" / "tags" / "allowlist.json")
LEAK_INPUT = "a song stuck in your head"
LEAK_VERDICT = "can't get you out of my head – kylie minogue"


def test_detector_flags_the_leak_and_other_celebrity_shapes():
    assert celebrity_verdict_reason(LEAK_VERDICT, ALLOW)
    assert celebrity_verdict_reason("riders on the storm — the doors", ALLOW)
    assert celebrity_verdict_reason("nightcall - kavinsky", ALLOW)
    assert celebrity_verdict_reason("taylor swift", ALLOW)  # allowlisted public figure, no credit dash
    assert celebrity_verdict_reason("drivers license — olivia rodrigo", ALLOW)


def test_detector_leaves_plain_conceptual_verdicts_alone():
    for v in ("cold pizza", "harvest moon", "a good book by the window", "stargazing", "junk drawer",
              "going-to-the-sun road", "bioluminescent waves", "dying of laughter", "patience",
              "roast beef with yorkshire pudding", "michael jordan, 1995–96"):
        assert celebrity_verdict_reason(v, ALLOW) is None, v


def test_conceptual_input_with_celebrity_verdict_is_skipped_and_next_input_posts(tmp_path):
    (tmp_path / "state").mkdir()
    now = datetime(2026, 12, 26, 14, 20, tzinfo=ET)  # 20:20 Madrid, the leaked slot's hour
    jobs = [Job("p-a-song-stuck-in-your-head", LEAK_INPUT, ("tiktok",), notes="pool:concept"),
            Job("p-power-outage-at-night", "power outage at night", ("tiktok",), notes="pool:concept")]
    out, creates, log = _live(tmp_path, jobs, {**BUFFER_ENV, **ON}, now,
                              {"p-a-song-stuck-in-your-head": LEAK_VERDICT,
                               "p-power-outage-at-night": "stargazing"}, allow=ALLOW)
    assert [(o.job_id, o.status) for o in out] == [
        ("p-a-song-stuck-in-your-head", "skipped_celeb_verdict"), ("p-power-outage-at-night", "published")]
    assert "kylie minogue" in out[0].detail
    assert [c["text"] for c in creates] == ["power outage at night → stargazing"]
    assert not any("kylie" in (r.get("caption") or "") for r in log.rows())


def test_allowlisted_celebrity_verdict_from_conceptual_pool_is_skipped(tmp_path):
    (tmp_path / "state").mkdir()
    now = datetime(2026, 12, 26, 14, 20, tzinfo=ET)
    jobs = [Job("p-pop", "comfort show", ("tiktok",), notes="pool:concept")]
    out, creates, _log = _live(tmp_path, jobs, {**BUFFER_ENV, **ON}, now, {"p-pop": "taylor swift"}, allow=ALLOW)
    assert [o.status for o in out] == ["skipped_celeb_verdict"]
    assert creates == []
