import json
from datetime import datetime, timezone

import area_daily_supply as ads
import area_search
import telegram_channel_prompt as tcp


def _job(vid, location, price="₹50 Lakhs", facts="2 bedrooms."):
    return {
        "video_id": vid,
        "status": "auto_approved",
        "source_url": f"https://www.youtube.com/watch?v={vid}",
        "property_location": location,
        "property": {"property_type": "Independent House", "price": price},
        "verified_facts": facts,
    }


def _write_jobs(tmp_path, jobs):
    d = tmp_path / "jobs"
    d.mkdir()
    for job in jobs:
        (d / f"{job['video_id']}.json").write_text(json.dumps(job), encoding="utf-8")
    return d


class _Resp:
    ok = True
    status_code = 200
    content = b"x"
    text = ""

    def __init__(self, n):
        self.n = n

    def json(self):
        return {"ok": True, "result": {"message_id": self.n}}


def test_tops_up_only_empty_areas_and_never_repeats(tmp_path, monkeypatch):
    jobs = _write_jobs(tmp_path, [
        _job("k1", "Karamadai, Coimbatore"),
        _job("v1", "Vadavalli, Coimbatore"),
        _job("s1", "Kalapatti, Coimbatore"),
        _job("s2", "Saravanampatti, Coimbatore", facts="Plot already sold."),
        _job("i1", "Idigarai, Coimbatore"),
        _job("o1", "Singanallur, Coimbatore"),
    ])
    state = tmp_path / "posted.json"
    now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)  # 17:30 IST
    state.write_text(json.dumps({"posted": [
        {"video_id": "x", "key": "x", "area": "Vadavalli", "posted_at": "2026-12-20T01:00:00+00:00"},
    ]}), encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_PROMPT_CHANNEL", "@chan")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TOKEN")
    monkeypatch.setattr(ads, "_published_dates", lambda: {})
    calls = []
    monkeypatch.setattr(tcp.requests, "post",
                        lambda url, **kw: calls.append(kw["data"]["caption"]) or _Resp(len(calls)))

    out = ads.run(state_path=state, jobs_dir=jobs, now=now)
    assert out["Vadavalli"].startswith("already")
    assert [c.splitlines()[-1] for c in calls] == [
        "Channel: smartbuycart7", "Channel: veeducbe7", "Channel: veeduvaanga"]
    assert not any("s2" in c for c in calls)  # sold listing skipped
    posted = json.loads(state.read_text())["posted"]
    assert {p["area"] for p in posted[1:]} == {"Karamadai", "Saravanampatti", "Idigarai"}
    assert all(p["source"] == "area_backfill" for p in posted[1:])

    # Second run the same day: every area covered, nothing new is posted.
    ads.run(state_path=state, jobs_dir=jobs, now=now)
    assert len(calls) == 3
    # Forced test for Karamadai: no unsent listing left, so still nothing.
    out = ads.run(state_path=state, jobs_dir=jobs, now=now, test_area="Karamadai")
    assert out["Karamadai"].startswith("no unsent") and len(calls) == 3


def test_area_search_query_and_no_key(monkeypatch, tmp_path):
    zone = {"area": "Vadavalli", "search_terms": ["Vadavalli", "Koundampalayam"]}
    q = area_search.build_query(zone)
    assert '"Vadavalli"|"Koundampalayam"' in q and "Coimbatore" in q
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    assert area_search.search_areas(tmp_path / "s.json") == []
