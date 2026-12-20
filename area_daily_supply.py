"""Daily area supply for @cbepropertyprompts: at least one prompt per focus area.

Run once or twice in the evening (IST). For each of Karamadai, Vadavalli,
Saravanampatti and Idigarai it counts the prompts already posted to the public
channel today (IST). If an area has none, it posts the best recent listing
from that area that has never been posted (dedupe by video ID, and by
project + price + location), so the channel gets 4+ prompts a day.

"Best recent": newest YouTube publish date first, listings marked sold are
skipped, and only prompts that pass every compulsory-field check are used.
Bright's own Telegram messages are not touched.

Usage:
  python area_daily_supply.py                 # top up areas with nothing today
  python area_daily_supply.py --dry-run       # print what would be posted
  python area_daily_supply.py --test-area Vadavalli   # post one prompt for that
                                                      # area now, even if it
                                                      # already had one today
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re

from area_zones import area_names, classify_job
import telegram_channel_prompt as tcp

IST = timezone(timedelta(hours=5, minutes=30))
JOBS = Path("data/video_jobs")
PROPERTIES_CSV = Path("data/properties.csv")
RECENT_DAYS = 30
_SOLD = re.compile(r"\b(sold\s*out|already\s+sold|sold)\b", re.I)
_NOT_SOLD = re.compile(r"\b(not|un)\s*sold\b", re.I)


def _published_dates(path: Path = PROPERTIES_CSV) -> dict[str, str]:
    dates: dict[str, str] = {}
    try:
        with path.open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file):
                vid = (row.get("video_id") or "").strip()
                if vid:
                    dates[vid] = (row.get("published_at") or "").strip()
    except OSError:
        pass
    return dates


def _looks_sold(job: dict) -> bool:
    text = " ".join(str(job.get(k) or "") for k in ("property_location", "verified_facts"))
    text = _NOT_SOLD.sub("", text)
    return bool(_SOLD.search(text))


def _posted_today(state: dict, jobs_by_id: dict[str, dict], today: str) -> dict[str, int]:
    counts = {area: 0 for area in area_names()}
    for item in state.get("posted", []):
        try:
            when = datetime.fromisoformat(item.get("posted_at", "")).astimezone(IST)
        except ValueError:
            continue
        if when.date().isoformat() != today:
            continue
        area = item.get("area")
        if not area:  # entries from before the Area line existed
            job = jobs_by_id.get(item.get("video_id", ""))
            area = classify_job(job)["area"] if job else ""
        if area in counts:
            counts[area] += 1
    return counts


def load_jobs(jobs_dir: Path = JOBS) -> dict[str, dict]:
    jobs = {}
    for path in jobs_dir.glob("*.json"):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        jobs[str(job.get("video_id") or path.stem)] = job
    return jobs


def candidates(area: str, jobs: dict[str, dict], state: dict, dates: dict[str, str]) -> list[dict]:
    """Postable, never-posted, unsold listings in the area, best first."""
    found = []
    recent_cutoff = (datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)).strftime("%Y-%m-%d")
    for vid, job in jobs.items():
        if job.get("status") not in {"auto_approved", "approved"}:
            continue
        zone = classify_job(job)
        if zone["area"] != area or _looks_sold(job):
            continue
        message, _ = tcp.build_channel_prompt(job)
        if message is None or tcp.already_posted(job, state):
            continue
        published = dates.get(vid, "")
        # Recent first, then a named zone locality before a "road side" match,
        # then newest, then the richer prompt.
        rank = (published[:10] >= recent_cutoff, zone["match_type"] == "locality",
                published, message.count("\n"), vid)
        found.append((rank, job))
    found.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in found]


def run(dry_run: bool = False, test_area: str | None = None,
        state_path: Path = tcp.DEFAULT_STATE, jobs_dir: Path = JOBS,
        now: datetime | None = None) -> dict[str, str]:
    """Returns {area: outcome}. Never raises for a single failed post."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(IST).date().isoformat()
    jobs = load_jobs(jobs_dir)
    dates = _published_dates()
    state = tcp._load_state(state_path)
    counts = _posted_today(state, jobs, today)
    areas = area_names()
    if test_area:
        match = [a for a in areas if a.casefold() == test_area.casefold()]
        if not match:
            raise SystemExit(f"Unknown area {test_area!r}; use one of {', '.join(areas)}")
        areas = match

    outcomes = {}
    for area in areas:
        if counts.get(area, 0) >= 1 and not test_area:
            outcomes[area] = f"already {counts[area]} today"
            continue
        picks = candidates(area, jobs, state, dates)
        if not picks:
            outcomes[area] = "no unsent listing with price, location, type and YouTube link"
            print(f"{area}: {outcomes[area]}")
            continue
        job = picks[0]
        vid = job.get("video_id")
        if dry_run:
            message, _ = tcp.build_channel_prompt(job)
            print(f"[dry-run] {area}: would post {vid} ({dates.get(vid, '?')})\n{message}\n")
            outcomes[area] = f"dry-run {vid}"
            continue
        message_id = tcp.post_to_channel(job, state_path=state_path, source="area_backfill")
        outcomes[area] = f"posted {vid} message_id={message_id}" if message_id else f"post failed for {vid}"
        print(f"{area}: {outcomes[area]}")
        state = tcp._load_state(state_path)  # reload so the next area sees this post
    print(f"Area supply {today} (IST): " + json.dumps(outcomes, ensure_ascii=False))
    return outcomes


def main() -> None:
    parser = argparse.ArgumentParser(description="Make sure each focus area gets a prompt today")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--test-area", help="Post one prompt for this area now (Karamadai/Vadavalli/Saravanampatti/Idigarai)")
    parser.add_argument("--state-file", type=Path, default=tcp.DEFAULT_STATE)
    args = parser.parse_args()
    run(dry_run=args.dry_run, test_area=args.test_area, state_path=args.state_file)


if __name__ == "__main__":
    main()
