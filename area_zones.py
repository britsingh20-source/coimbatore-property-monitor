"""Place a property in one of the four focus areas (config/area_zones.json).

Karamadai -> smartbuycart7, Vadavalli -> kathavuen,
Saravanampatti -> veeducbe7, Idigarai -> veeduvaanga, anything else -> Other/AUTO.

Only the verified property location (and project name) is used, never the
facts text, so a "near Saravanampatti" remark cannot move a listing.
"""
from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path

from location_matcher import contains_phrase, normalize

CONFIG_PATH = Path("config/area_zones.json")
OTHER_AREA = "Other"
OTHER_CHANNEL = "AUTO"


@lru_cache(maxsize=1)
def load_zones() -> tuple[dict, ...]:
    with CONFIG_PATH.open(encoding="utf-8") as file:
        return tuple(json.load(file).get("zones", []))


def area_names() -> list[str]:
    return [zone["area"] for zone in load_zones()]


def channel_for(area: str) -> str:
    for zone in load_zones():
        if zone["area"].casefold() == str(area or "").casefold():
            return zone["channel"]
    return OTHER_CHANNEL


def _first_position(text: str, alias: str) -> int | None:
    """Character position of the alias in the normalized text (for 'most specific
    wins': listings are written 'street, locality, broader area, city')."""
    if not contains_phrase(text, alias):
        return None
    needle = normalize(alias)
    haystack = normalize(text)
    index = haystack.find(needle)
    return index if index >= 0 else len(haystack)  # fuzzy hit: position unknown, rank last


def classify_text(*values: str) -> dict:
    text = " , ".join(str(v or "") for v in values if v)
    best = None  # (position, area, channel, locality)
    for zone in load_zones():
        for locality, aliases in zone.get("localities", {}).items():
            for alias in (locality, *aliases):
                pos = _first_position(text, alias)
                if pos is not None and (best is None or pos < best[0]):
                    best = (pos, zone["area"], zone["channel"], locality, "locality")
    if best is None:
        for zone in load_zones():
            if any(contains_phrase(text, word) for word in zone.get("road_side_exclude", [])):
                continue
            for alias in zone.get("road_side", []):
                pos = _first_position(text, alias)
                if pos is not None and (best is None or pos < best[0]):
                    best = (pos, zone["area"], zone["channel"], alias, "road_side")
    if best is None:
        return {"area": OTHER_AREA, "channel": OTHER_CHANNEL, "matched": "", "match_type": ""}
    return {"area": best[1], "channel": best[2], "matched": best[3], "match_type": best[4]}


def classify_job(job: dict) -> dict:
    prop = job.get("property") or {}
    location = str(job.get("property_location") or "")
    result = classify_text(location)
    if result["area"] == OTHER_AREA:
        project = str(job.get("project_name") or prop.get("project_name") or "")
        if project:
            result = classify_text(project)
    return result
