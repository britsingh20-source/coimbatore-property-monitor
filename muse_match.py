"""Match a Muse video that came in without a VIDEO_ID to its property prompt.

Muse reads the prompt from @cbepropertyprompts and its own voice speaks the property details,
so a small audio track (plus three small frames) is enough to tell which prompt it was.
All pending prompts are candidates (newest first). Returns a VIDEO_ID only when Gemini is confident.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

MODEL = os.environ.get("GEMINI_MUSE_MATCH_MODEL", "gemini-2.5-flash")
MIN_CONFIDENCE = float(os.environ.get("MUSE_MATCH_MIN_CONFIDENCE", "0.8"))
MAX_CANDIDATES = int(os.environ.get("MUSE_MATCH_CANDIDATES", "1000"))
MISSING = {"", "NOT SPECIFIED", "UNKNOWN", "N/A", "NONE", "NULL"}


def _facts(video_id: str) -> str:
    path = Path("data/video_jobs") / f"{video_id}.json"
    if not path.exists():
        return ""
    job = json.loads(path.read_text(encoding="utf-8"))
    prop = job.get("property") or {}
    parts = [str(job.get("property_location") or "")]
    for key in ("property_type", "bhk", "land_area", "built_up_area", "price", "facing", "approval"):
        value = str(prop.get(key) or "").strip()
        if value.upper() not in MISSING:
            parts.append(f"{key}: {value}")
    return " | ".join(p for p in parts if p)


def candidates(queue: dict, pending_ids: list[str]) -> list[tuple[str, str]]:
    pending = set(pending_ids)
    rows = [p for p in queue.get("prompts", []) if p.get("video_id") in pending]
    rows.sort(key=lambda p: str(p.get("sent_at") or ""), reverse=True)
    out = []
    for row in rows[:MAX_CANDIDATES]:
        facts = _facts(row["video_id"])
        if facts:
            out.append((row["video_id"], facts))
    return out


def _extract(video: Path, tmp: Path) -> tuple[bytes, list[bytes]]:
    audio = tmp / "a.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
                    "-b:a", "32k", str(audio)], check=False)
    frames = []
    for i, t in enumerate(("1", "4", "8")):
        f = tmp / f"f{i}.jpg"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", t, "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "6", str(f)], check=False)
        if f.exists():
            frames.append(f.read_bytes())
    return (audio.read_bytes() if audio.exists() else b""), frames


def match(video_bytes: bytes, queue: dict, pending_ids: list[str]) -> tuple[str, dict]:
    """Return (video_id or "", details)."""
    cands = candidates(queue, pending_ids)
    if not cands:
        return "", {"reason": "no candidates"}
    from google import genai
    from google.genai import types

    with tempfile.TemporaryDirectory(prefix="muse-match-") as td:
        tmp = Path(td)
        video = tmp / "v.mp4"
        video.write_bytes(video_bytes)
        audio, frames = _extract(video, tmp)
    listing = "\n".join(f"{vid}: {facts}" for vid, facts in cands)
    instruction = (
        "This is a short AI-made property video (Coimbatore, Tamil/Thanglish/English voice). "
        "Using what the voice says and what the frames show (on-screen text, plot/house type), pick which ONE "
        "listing below it was made from. Match on location, price, size, type and facing. "
        "Listings are newest first; if several listings are the same project with the same facts, pick the newest one. "
        "If none clearly fits, return an empty video_id.\n\nListings:\n" + listing +
        '\n\nReply only with JSON: {"video_id": "...", "confidence": 0.0-1.0, "heard": "short summary"}'
    )
    parts = [types.Part.from_text(text=instruction)]
    if audio:
        parts.append(types.Part.from_bytes(data=audio, mime_type="audio/mp3"))
    parts += [types.Part.from_bytes(data=f, mime_type="image/jpeg") for f in frames]
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    response = client.models.generate_content(model=MODEL, contents=[types.Content(role="user", parts=parts)])
    text = (response.text or "").strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    result = json.loads(m.group(0)) if m else {}
    vid = str(result.get("video_id") or "").strip()
    conf = float(result.get("confidence") or 0)
    valid = {c[0] for c in cands}
    if vid in valid and conf >= MIN_CONFIDENCE:
        return vid, result
    return "", result


def channel_posted_ids() -> list[str]:
    path = Path("data/telegram_channel_posted.json")
    if not path.exists():
        return []
    posted = json.loads(path.read_text(encoding="utf-8")).get("posted", [])
    rows = list(posted.values()) if isinstance(posted, dict) else posted
    rows.sort(key=lambda r: str(r.get("posted_at") or ""), reverse=True)
    return [r["video_id"] for r in rows if r.get("video_id")]


def match_caption(caption: str, queue: dict, pending_ids: list[str]) -> tuple[str, dict]:
    """Match a Muse delivery caption (area, price, channel) to its prompt. Text only, cheap.

    Prompts posted to @cbepropertyprompts come first (Muse works from those), then other pending prompts.
    """
    seen, ordered = set(), []
    for vid in channel_posted_ids() + [c[0] for c in candidates(queue, pending_ids)]:
        if vid not in seen:
            seen.add(vid)
            ordered.append(vid)
    cands = [(vid, _facts(vid)) for vid in ordered[:MAX_CANDIDATES]]
    cands = [c for c in cands if c[1]]
    if not cands or not caption.strip():
        return "", {"reason": "no candidates or empty caption"}
    from google import genai

    listing = "\n".join(f"{vid}: {facts}" for vid, facts in cands)
    instruction = (
        "A video generator (Meta Muse) delivered a Coimbatore property video with this caption:\n"
        f"<<<{caption.strip()}>>>\n"
        "Pick which ONE listing below it was made from. Match on area, price, property type and size. "
        "Listings near the top were posted most recently and are the most likely. If several listings are the "
        "same property with the same facts, pick the first one. If none clearly fits, return an empty video_id.\n\n"
        "Listings:\n" + listing +
        '\n\nReply only with JSON: {"video_id": "...", "confidence": 0.0-1.0, "reason": "short"}'
    )
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    text = (client.models.generate_content(model=MODEL, contents=instruction).text or "").strip()
    m = re.search(r"\{.*\}", text, flags=re.S)
    result = json.loads(m.group(0)) if m else {}
    vid = str(result.get("video_id") or "").strip()
    conf = float(result.get("confidence") or 0)
    if vid in {c[0] for c in cands} and conf >= MIN_CONFIDENCE:
        return vid, result
    return "", result
