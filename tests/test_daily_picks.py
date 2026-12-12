import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "autopost"))
import daily_picks as dp  # noqa: E402


def item(key, score, platform="Instagram"):
    return {"key": key, "score": score, "platform": platform, "url": "https://x/" + key, "title": key,
            "likes": 1, "comments": 0, "age": 1.0}


CHANNELS = [{"slug": s, "name": s} for s in ("a", "b", "c", "d", "e")]


def test_no_post_in_two_channels_and_no_recent_repeat():
    shared = [item(f"ig:{i}", 100 - i) for i in range(40)]
    ig = {c["slug"]: list(shared) for c in CHANNELS}
    yt = [item(f"yt:{i}", 50 - i, "YouTube") for i in range(30)]
    picks = dp.assign(CHANNELS, ig, yt, {"ig:0", "ig:1"}, 10, 7, 3)
    keys = [x["key"] for p in picks.values() for x in p]
    assert len(keys) == len(set(keys)) == 50
    assert "ig:0" not in keys and "ig:1" not in keys
    assert all(len(p) == 10 for p in picks.values())


def test_youtube_fills_when_instagram_is_short():
    ig = {"a": [item("ig:1", 5)], "b": [], "c": [], "d": [], "e": []}
    yt = [item(f"yt:{i}", 50 - i, "YouTube") for i in range(60)]
    picks = dp.assign(CHANNELS, ig, yt, set(), 10, 7, 0)
    assert picks["a"][0]["key"] == "ig:1"
    assert all(len(p) == 10 for p in picks.values())


def test_related_filter():
    area = dp.locality_words()
    assert dp.is_related("2BHK house for sale in Saravanampatti", area)
    assert dp.is_related("Villa sale Coimbatore DTCP approved", area)
    assert not dp.is_related("Biryani in Coimbatore", area)
    assert not dp.is_related("3BHK house for sale in Chennai", area)
    assert not dp.is_related("House for rent in Coimbatore", area)


def test_message_has_links_and_escapes():
    msg = dp.format_message({"name": "Kathavu En", "instagram_handle": "kathavuen"},
                            [item("ig:1", 1) | {"title": "2BHK <villa> & plot"}], "Sat 12 Dec", True)
    assert "Sample" in msg and "&lt;villa&gt; &amp; plot" in msg and 'href="https://x/ig:1"' in msg


def test_word_boundaries():
    area = dp.locality_words()
    assert dp.is_related("Current price 2BHK house Coimbatore", area)
    assert dp.is_related("#2bhk #houseforsale #coimbatore", area)
    assert not dp.is_related("Best website for Coimbatore wholesale", area)


def test_hashtag_only_captions():
    area = dp.locality_words()
    assert dp.is_related("Dream home ✨ #coimbatorehouse #villaforsale", area)
    assert not dp.is_related("Modular kitchen ideas #coimbatoreinteriors #homedecor", area)


def test_same_post_reposted_goes_to_one_channel_only():
    ig = {c["slug"]: [] for c in CHANNELS}
    ig["a"] = [item("ig:1", 9) | {"title": "Weekend farmhouse near Sulur for sale"}]
    ig["b"] = [item("ig:2", 8) | {"title": "Weekend farmhouse near Sulur for sale"}]
    picks = dp.assign(CHANNELS, ig, [], set(), 10, 7, 0)
    keys = [x["key"] for p in picks.values() for x in p]
    assert keys.count("ig:1") + keys.count("ig:2") == 1


def test_clean_comment_blocks_links_numbers_and_promotion():
    assert dp.clean_comment("Saravanampatti la 3BHK semma elevation 👌") == "Saravanampatti la 3BHK semma elevation 👌"
    assert dp.clean_comment("Call 9876543210 for details") == ""
    assert dp.clean_comment("Nice villa, check our page for more") == ""
    assert dp.clean_comment("Super #villa") == ""
    assert dp.clean_comment("Nice") == ""


def test_message_shows_copyable_comment():
    it = item("ig:1", 1) | {"comment": "East facing 2BHK, garden space super ah iruku"}
    msg = dp.format_message({"name": "Veedu Vaanga", "instagram_handle": "veeduvaanga"}, [it], "Sat 12 Dec", False)
    assert "<code>East facing 2BHK, garden space super ah iruku</code>" in msg


def test_gemini_comments_parses_and_filters(monkeypatch):
    class R:
        ok, status_code = True, 200

        def json(self):
            text = '[{"n": 1, "comment": "Vadavalli la old home, nalla location"}, {"n": 2, "comment": "Call 9876543210"}]'
            return {"candidates": [{"content": {"parts": [{"text": text}]}}]}

    monkeypatch.setattr(dp.requests, "post", lambda *a, **k: R())
    out = dp.gemini_comments([item("ig:1", 1), item("ig:2", 1)], "k", "m", set())
    assert out == ["Vadavalli la old home, nalla location", ""]


def test_app_usage_header():
    class R:
        headers = {"x-app-usage": '{"call_count": 82, "total_time": 10, "total_cputime": 5}'}
    assert dp.app_usage(R()) == 82
    R.headers = {}
    assert dp.app_usage(R()) == 0


def test_own_posts_are_skipped():
    assert dp.is_own_post("2BHK villa call 90037 87621", {"9003787621"})
    assert not dp.is_own_post("2BHK villa call 98765 43210", {"9003787621"})
