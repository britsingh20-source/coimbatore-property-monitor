"""Post each property prompt to a public Telegram channel
(TELEGRAM_PROMPT_CHANNEL) for Muse: one post whose caption is the fact-only
PROMPT block and whose attachment is the full detailed Gemini/Veo prompt
(same as the owner's), with all phone numbers removed.

Safety rules:
- Bot token comes only from the TELEGRAM_BOT_TOKEN environment variable.
- Price, Location, Type and the YouTube link are compulsory; otherwise the
  prompt is skipped.
- Each prompt carries an `Area:` line (Karamadai / Vadavalli / Saravanampatti /
  Idigarai, from config/area_zones.json) and `Channel:` set to that area's
  Instagram channel; properties outside the four zones get Area: Other and
  Channel: AUTO.
- Only fields already verified in the job are used; unknown fields are omitted.
- Phone numbers are never included (Muse adds each channel's own number).
- One post per property, tracked in data/telegram_channel_posted.json.
- Every failure is logged and swallowed, so the owner's message is unaffected.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

import requests

from area_zones import classify_job

JOBS = Path("data/video_jobs")
DEFAULT_STATE = Path("data/telegram_channel_posted.json")

_UNKNOWN = {"", "NOT SPECIFIED", "NOT AVAILABLE", "N/A", "NA", "UNKNOWN", "NONE", "NULL", "-"}
_PHONE = re.compile(r"(?:\+?91[\s-]*)?(?<!\d)\d(?:[\s-]*\d){9,}(?!\d)")
_CONTACT_WORDS = re.compile(r"\b(call|contact|whats\s*app|phone|mobile|ph\.?|mob\.?)\b", re.I)
_LOCATION_NOISE = re.compile(r"^(coimbatore|covai|kovai|tamil\s*nadu|tn|india|coimbatore\s+district)$", re.I)
_PRICE_PLACEHOLDER = re.compile(r"^(call|contact|ask|on request|negotiable|price on request)\b", re.I)


def _known(value) -> str:
    text = " ".join(str(value or "").split())
    return "" if text.upper() in _UNKNOWN else text


def _has_phone(text: str) -> bool:
    return bool(_PHONE.search(text))


def _clean_field(value) -> str:
    """Return the verified value, or '' if unknown or it carries a phone number."""
    text = _known(value)
    if not text or _has_phone(text):
        return ""
    return text


def _area_location(raw) -> str:
    text = _known(raw)
    if not text:
        return ""
    parts = [p.strip() for p in text.split(",") if p.strip()]
    parts = [
        p for p in parts
        if not _LOCATION_NOISE.match(p) and not re.fullmatch(r"[\d\s-]{5,}", p)
    ]
    if not parts:
        return ""  # only "Coimbatore" known: no verified area
    area = re.sub(r"\s*-?\s*\d{6}$", "", parts[-1]).strip()
    return f"{area}, Coimbatore" if area else ""


def _type(raw) -> str:
    text = _known(raw).lower()
    if not text:
        return ""
    found = set()
    if re.search(r"apartment|flat", text):
        found.add("Apartment")
    if "villa" in text:
        found.add("Villa")
    if re.search(r"house|duplex|bungalow|independent building|\bhome\b", text):
        found.add("Independent House")
    if re.search(r"plot|land|\bsite\b", text):
        found.add("Residential Plot")
    if found == {"Villa", "Independent House"}:
        return "Villa"
    return found.pop() if len(found) == 1 else ""  # ambiguous/other -> unknown


def _price(raw) -> str:
    text = _clean_field(raw)
    if not text or _PRICE_PLACEHOLDER.match(text) or not re.search(r"\d", text):
        return ""
    return text


def _facts(raw) -> list[str]:
    if isinstance(raw, list):
        items = [str(x) for x in raw]
    else:
        text = str(raw or "")
        # verified_facts is stored as sentences joined by ".,"
        items = re.split(r"\.\s*,\s+|\n+|;\s*", text)
    facts = []
    for item in items:
        fact = " ".join(item.split()).strip(" .,;")
        if not fact or fact.upper() in _UNKNOWN:
            continue
        if _has_phone(fact) or _CONTACT_WORDS.search(fact):
            continue
        if fact not in facts:
            facts.append(fact)
    return facts


def _youtube(url) -> str:
    text = _known(url)
    return text if re.match(r"https?://(www\.|m\.)?(youtube\.com|youtu\.be)/", text) else ""


def _project(job: dict) -> str:
    prop = job.get("property") or {}
    for value in (job.get("project_name"), prop.get("project_name"), job.get("project"), prop.get("project")):
        text = _clean_field(value)
        if text:
            return text
    return ""


def build_channel_prompt(job: dict) -> tuple[str | None, str]:
    """Return (message, reason). message is None when it must not be posted."""
    prop = job.get("property") or {}
    price = _price(prop.get("price"))
    location = _area_location(job.get("property_location"))
    ptype = _type(prop.get("property_type"))
    youtube = _youtube(job.get("source_url"))
    missing = [
        name for name, value in (
            ("Price", price), ("Location", location), ("Type", ptype), ("YouTube", youtube),
        ) if not value
    ]
    if missing:
        return None, "missing compulsory " + ", ".join(missing)

    lines = ["PROMPT"]
    project = _project(job)
    if project:
        lines.append(f"Project: {project}")
    zone = classify_job(job)
    lines.append(f"Area: {zone['area']}")
    lines.append(f"Location: {location}")
    lines.append(f"Type: {ptype}")
    land = _clean_field(prop.get("land_area"))
    if land:
        lines.append(f"Land: {land}")
    lines.append(f"Price: {price}")
    approval = _clean_field(prop.get("approval"))
    if approval:
        lines.append(f"Approval: {approval}")
    facts = _facts(job.get("verified_facts"))
    if facts:
        lines.append("Facts: " + "; ".join(facts))
    lines.append(f"YouTube: {youtube}")
    lines.append(f"Channel: {zone['channel']}")
    message = "\n".join(lines)
    if _has_phone(message.replace(youtube, "")):
        return None, "phone number detected in prompt"
    return message, "ok"


CAPTION_LIMIT = 1024  # Telegram caption limit for sendDocument


def fit_caption(message: str, limit: int = CAPTION_LIMIT) -> str:
    """Keep the PROMPT block within Telegram's caption limit by dropping
    whole facts from the end (the full facts stay in the attached prompt)."""
    if len(message) <= limit:
        return message
    lines = message.split("\n")
    idx = next((i for i, l in enumerate(lines) if l.startswith("Facts: ")), None)
    if idx is not None:
        facts = lines[idx][len("Facts: "):].split("; ")
        while facts:
            facts.pop()
            lines[idx] = "Facts: " + "; ".join(facts) if facts else ""
            candidate = "\n".join(l for l in lines if l)
            if len(candidate) <= limit:
                return candidate
        lines = [l for l in lines if l]
    candidate = "\n".join(lines)
    return candidate if len(candidate) <= limit else ""


def build_detailed_prompt(job: dict) -> str:
    """The same detailed Gemini/Veo prompt the owner receives, with every
    phone number removed (Muse adds each channel's own number later)."""
    from veo_prompt import CONTACT_NUMBER, build_veo_prompt

    text = build_veo_prompt(job)
    text = text.replace(f"  |  SITE VISIT: {CONTACT_NUMBER}", "")
    text = text.replace("Keep the location and contact number visible.", "Keep the location visible.")
    text = text.replace("no third-party phone numbers", "no phone numbers")
    text = _PHONE.sub("", text.replace(CONTACT_NUMBER, ""))
    return text


def _dedupe_key(job: dict) -> str:
    prop = job.get("property") or {}
    parts = (_project(job), _price(prop.get("price")), _area_location(job.get("property_location")))
    return "|".join(re.sub(r"[^a-z0-9]+", "", p.lower()) for p in parts)


def _load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            print(f"Channel state {path} unreadable; refusing to post to avoid duplicates.")
            raise
    return {"posted": []}


def already_posted(job: dict, state: dict) -> bool:
    video_id = str(job.get("video_id") or "").strip()
    key = _dedupe_key(job)
    return any(
        (video_id and item.get("video_id") == video_id) or item.get("key") == key
        for item in state.get("posted", [])
    )


def post_to_channel(job: dict, bot_token: str | None = None, channel: str | None = None,
                    state_path: Path = DEFAULT_STATE, dry_run: bool = False,
                    source: str = "new") -> int | None:
    """Post one job to the channel. Never raises; returns message_id or None."""
    video_id = str(job.get("video_id") or "").strip()
    try:
        channel = (channel if channel is not None else os.environ.get("TELEGRAM_PROMPT_CHANNEL", "")).strip()
        if not channel:
            print("TELEGRAM_PROMPT_CHANNEL not set; skipping channel post.")
            return None
        message, reason = build_channel_prompt(job)
        if message is None:
            print(f"Channel post skipped for {video_id}: {reason}")
            return None
        state = _load_state(state_path)
        if already_posted(job, state):
            print(f"Channel post skipped for {video_id}: already posted")
            return None
        if dry_run:
            print(f"[dry-run] Would post to {channel}:\n--- caption ---\n{fit_caption(message)}"
                  f"\n--- attached prompt ---\n{build_detailed_prompt(job)}")
            return None
        bot_token = (bot_token if bot_token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
        if not bot_token:
            print("TELEGRAM_BOT_TOKEN not set; skipping channel post.")
            return None
        caption = fit_caption(message)
        detailed = build_detailed_prompt(job)
        if not caption or not detailed.strip():
            print(f"Channel post skipped for {video_id}: could not build caption/prompt")
            return None
        url_free = re.sub(r"https?://\S+", "", caption + "\n" + detailed)
        if _has_phone(url_free):
            print(f"Channel post skipped for {video_id}: phone number detected")
            return None
        try:
            from veo_prompt import telegram_filename
            filename = telegram_filename(job)
        except Exception:
            filename = f"{video_id or 'property'}_prompt.txt"
        if not filename.lower().endswith(".txt"):
            filename += ".txt"
        response = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendDocument",
            data={"chat_id": channel, "caption": caption},
            files={"document": (filename, detailed.encode("utf-8"), "text/plain; charset=utf-8")},
            timeout=60,
        )
        body = response.json() if response.content else {}
        if not response.ok or not body.get("ok"):
            print(f"Channel post failed for {video_id} (HTTP {response.status_code}): "
                  f"{str(body.get('description') or response.text)[:300]}")
            return None
        message_id = (body.get("result") or {}).get("message_id")
        state.setdefault("posted", []).append({
            "video_id": video_id,
            "key": _dedupe_key(job),
            "area": classify_job(job)["area"],
            "source": source,
            "channel": channel,
            "message_id": message_id,
            "posted_at": datetime.now(timezone.utc).isoformat(),
        })
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Posted prompt to channel {channel}: {video_id} message_id={message_id}")
        return message_id
    except Exception as exc:  # never break the owner's flow
        # Avoid leaking the token if it appears in an exception string.
        text = str(exc)
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        if token:
            text = text.replace(token, "***")
        print(f"Channel post error for {video_id}: {text[:300]}")
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Post one property prompt to TELEGRAM_PROMPT_CHANNEL")
    parser.add_argument("--video-id", required=True)
    parser.add_argument("--state-file", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--dry-run", action="store_true", help="Print the message without posting")
    args = parser.parse_args()
    job = json.loads((JOBS / f"{args.video_id}.json").read_text(encoding="utf-8"))
    post_to_channel(job, state_path=args.state_file, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
