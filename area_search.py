"""Per-area YouTube search for new property postings.

On top of the trusted-channel scan, each of the four focus zones
(config/area_zones.json) gets its own YouTube search for recent
"for sale" videos naming the zone's localities. Found videos join the normal
Gemini analysis queue, so every fact still goes through the same verification.

Quota: one search costs 100 YouTube API units, so each zone is searched at
most once every AREA_SEARCH_INTERVAL_HOURS (default 6): 4 zones x 4 a day =
1,600 units. Last search times are kept in data/area_search_state.json.
Any failure is logged and returns no videos, so the monitor is unaffected.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path

import requests

from area_zones import load_zones

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
STATE_PATH = Path("data/area_search_state.json")
INTERVAL_HOURS = float(os.environ.get("AREA_SEARCH_INTERVAL_HOURS", "6"))
LOOKBACK_DAYS = int(os.environ.get("AREA_SEARCH_LOOKBACK_DAYS", "3"))
MAX_RESULTS = int(os.environ.get("AREA_SEARCH_MAX_RESULTS", "10"))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"areas": {}}


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_query(zone: dict) -> str:
    """YouTube search treats '|' as OR."""
    places = "|".join(f'"{term}"' for term in zone.get("search_terms", [zone["area"]]))
    return f"({places}) (house|plot|villa|land) sale Coimbatore"


def _due(state: dict, area: str, now: datetime) -> bool:
    last = (state.get("areas", {}).get(area) or {}).get("last_search_at")
    if not last:
        return True
    try:
        return datetime.fromisoformat(last) + timedelta(hours=INTERVAL_HOURS) <= now
    except ValueError:
        return True


def search_zone(zone: dict, api_key: str, now: datetime) -> list[dict]:
    params = {
        "part": "snippet",
        "type": "video",
        "order": "date",
        "q": build_query(zone),
        "publishedAfter": (now - timedelta(days=LOOKBACK_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "maxResults": max(1, min(50, MAX_RESULTS)),
        "regionCode": "IN",
        "key": api_key,
    }
    response = requests.get(f"{YOUTUBE_API}/search", params=params, timeout=30)
    response.raise_for_status()
    videos = []
    for item in response.json().get("items", []):
        video_id = (item.get("id") or {}).get("videoId")
        snippet = item.get("snippet") or {}
        if not video_id:
            continue
        thumbs = snippet.get("thumbnails") or {}
        thumb = next((thumbs[s].get("url", "") for s in ("high", "medium", "default") if s in thumbs), "")
        videos.append({
            "video_id": video_id,
            "title": snippet.get("title", "UNTITLED"),
            "description": snippet.get("description", ""),
            "published_at": snippet.get("publishedAt", ""),
            "channel_title": snippet.get("channelTitle", ""),
            "thumbnail": thumb,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "source_type": "area_search",
            "source_name": snippet.get("channelTitle", "") or f"{zone['area']} area search",
            "source_handle": "",
            "channel_id": snippet.get("channelId", ""),
            "search_area": zone["area"],
        })
    return videos


def search_areas(state_path: Path = STATE_PATH, now: datetime | None = None) -> list[dict]:
    """Search every zone that is due. Never raises."""
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key or INTERVAL_HOURS <= 0:
        return []
    now = now or _now()
    try:
        state = _load_state(state_path)
        zones = load_zones()
    except Exception as exc:
        print(f"Area search skipped: {exc}")
        return []
    results, seen = [], set()
    for zone in zones:
        area = zone["area"]
        if not _due(state, area, now):
            continue
        record = state.setdefault("areas", {}).setdefault(area, {})
        try:
            videos = search_zone(zone, api_key, now)
            added = 0
            for video in videos:
                if video["video_id"] not in seen:
                    seen.add(video["video_id"])
                    results.append(video)
                    added += 1
            record.update({"last_search_at": now.isoformat(), "last_found": added, "last_error": ""})
            print(f"Area search {area}: {added} recent video(s)")
        except Exception as exc:
            text = str(exc).replace(api_key, "***")
            record.update({"last_search_at": now.isoformat(), "last_error": text[:300]})
            print(f"Area search {area} failed: {text[:300]}")
    try:
        _save_state(state_path, state)
    except OSError as exc:
        print(f"Area search state not saved: {exc}")
    return results
