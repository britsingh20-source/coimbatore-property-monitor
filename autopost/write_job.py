"""Write an autopost job.json for one property clip, without a chat.

Does what Claude does by hand in the /property-autopost chat flow:
  - picks the next channel in the rotation (also counting jobs already waiting in this batch's inbox)
  - writes a Thanglish voiceover with Gemini (hook first, turns near 6 s and 12 s, room sizes, call to action)
  - keeps hooks, pivot phrases and opening words different from the recent jobs
  - builds the caption (3 hashtags, channel number), YouTube title and description
and checks every rule before it saves. Facts come only from data/video_jobs/<video_id>.json.

  python autopost/write_job.py --video-id c9m7GtMgzP4 --clip /tmp/clip.mp4 --inbox autopost/inbox \
      --batch 20261211-tg [--job-id 20261211-07 --revision 2 --channel kathavu-en]
Needs GEMINI_API_KEY. Model: AUTOPOST_SCRIPT_MODEL (default gemini-3.6-flash).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import JOBS_DIR, channel, load_config, now_ist, read_json, write_json  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
VIDEO_JOBS = REPO / "data" / "video_jobs"
DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
TURN1_POOL = ["Aana wait", "Ithu mattum illa", "Ippo paarunga", "Aana kelunga", "Sari, location sollren",
              "Enga irukku theriyuma", "Konjam kavaninga", "Itha kelunga", "Nalla news enna na", "Romba mukkiyam"]
TURN2_POOL = ["Innoru vishayam", "Mukkiyamaana vishayam", "Ulla vaanga", "Veetukulla poalaam", "Ippo ulla paarunga",
              "Inside tour paakalaam", "Ulla enna irukku na", "Adutha highlight", "Special enna na"]
BRAND = re.compile(r"(?<!#)\b(?!Coimbatore\b)[A-Z][A-Za-z]+\s+(Properties|Property|Realty|Real Estate|Realtors|Builders|Developers|Promoters|Estates|Homes|Housing)\b")


def norm(phrase: str) -> str:
    return re.sub(r"[^a-z ]", "", (phrase or "").lower()).strip()


DIRECT_WORDS = re.compile(r"direct (owner|builder)|no broker|without broker|owner direct|builder direct", re.I)


def spoken_group(group: str) -> str:
    words, i = [], 0
    while i < len(group):
        if i + 1 < len(group) and group[i] == group[i + 1] == "0":  # "double" only for zeros, as in the chat jobs
            words.append("double " + DIGITS[int(group[i])])
            i += 2
        else:
            words.append(DIGITS[int(group[i])])
            i += 1
    return " ".join(words)


def spoken_phone(phone: str) -> str:
    """9003787621 -> 'nine double zero three, seven eight seven, six two one' (4-3-3, like the chat jobs)."""
    d = re.sub(r"\D", "", phone)[-10:]
    return ", ".join(spoken_group(g) for g in (d[:4], d[4:7], d[7:]))


def recent_jobs(extra: list[dict]) -> list[dict]:
    jobs = [read_json(p, {}) for p in JOBS_DIR.glob("*.json")]
    jobs = [j for j in jobs if j.get("voice_text")] + [j for j in extra if j.get("voice_text")]
    jobs.sort(key=lambda j: (j.get("created_at") or "9", j.get("job_id") or ""))
    return jobs


def inbox_jobs(inbox: Path) -> list[dict]:
    return [read_json(p, {}) for p in sorted(inbox.glob("*/job.json"))]


def next_channel(cfg: dict, pending: list[dict]) -> str:
    order = [c["slug"] for c in cfg["channels"] if c.get("rotation", True)]
    known = {j.get("job_id"): j for j in [read_json(p, {}) for p in JOBS_DIR.glob("*.json")]}
    for j in pending:  # jobs in the inbox that have not rendered yet still take their turn
        known.setdefault(j.get("job_id"), {**j, "created_at": "9" + (j.get("job_id") or "")})
    jobs = [j for j in known.values() if j.get("channel") in order and j.get("status") != "rejected"]
    jobs.sort(key=lambda j: (j.get("created_at") or "", j.get("job_id") or ""))
    return order[(order.index(jobs[-1]["channel"]) + 1) % len(order)] if jobs else order[0]


def next_job_id(day: str, pending: list[dict]) -> str:
    ids = [p.stem for p in JOBS_DIR.glob(f"{day}-*.json")] + [j.get("job_id", "") for j in pending]
    nums = [int(m.group(1)) for i in ids if (m := re.fullmatch(rf"{day}-(\d+)", i or ""))]
    return f"{day}-{(max(nums) + 1 if nums else 1):02d}"


def avoid_lists(history: list[dict], batch: str) -> dict:
    last10, last6 = history[-10:], history[-6:]
    same_batch = [j for j in history if j.get("batch") == batch]
    pivots = {t.get("at_text", "").strip() for j in last6 + same_batch for t in j.get("turns", []) if t.get("at_text")}
    openings = [" ".join(j["voice_text"].split()[:4]) for j in last10]
    hooks = [j.get("hook") for j in last10 if j.get("hook")]
    return {"pivots": sorted(p for p in pivots if p), "openings": openings, "hooks": hooks,
            "last_format": (history[-1].get("hook") or {}).get("format") if history else None}


def build_prompt(prop: dict, ch: dict, phone_words: str, avoid: dict, direct: bool, feedback: str) -> str:
    free1 = [p for p in TURN1_POOL if p not in avoid["pivots"]]
    free2 = [p for p in TURN2_POOL if p not in avoid["pivots"]]
    return f"""You write the voiceover and caption for a 10-second AI property clip that gets slowed to about 28 seconds.
Channel: {ch['name']} (Coimbatore real estate, Instagram Reels + YouTube Shorts). Speaker: a friendly Coimbatore guy.
Language: Thanglish (Tamil words written in English letters, mixed with English). Never Tamil script.

PROPERTY FACTS (use only these; never invent; skip anything that says NOT SPECIFIED):
{json.dumps(prop, ensure_ascii=False, indent=1)}

VOICE_TEXT rules:
- 400 to 500 characters in total (spoken about 28-32 seconds). Write every number as English words, no digits at all
  ("one point five three crore", "forty two lakhs", "ten by sixteen", "seventy five percent").
- Order: 1) HOOK, positive and aspirational (a question, a myth-bust, a surprise or a budget angle). Never a negative
  daily-life pain scene. Do not start with any of these openings: {json.dumps(avoid['openings'], ensure_ascii=False)}.
  2) TURN 1 pivot phrase, which must start at about character 80-110, then where the property is (area, landmark).
  3) TURN 2 pivot phrase at about character 160-210, then the inside: room sizes for hall, kitchen, bedrooms if given,
  approval, parking, facing, loan, price, negotiable.
  4) End with the call to action that contains exactly: "{phone_words}" followed by "ku call pannunga" (you may vary
  the words before the number).
- Turn 1 pivot: pick one of {json.dumps(free1, ensure_ascii=False)} or a new short Thanglish pivot.
  Turn 2 pivot: pick one of {json.dumps(free2, ensure_ascii=False)} or a new one.
  Never use these recently used pivots: {json.dumps(avoid['pivots'], ensure_ascii=False)}.
- {"The facts say it is a direct owner/builder sale, so end strongly on 'no broker, direct builder' before the call to action." if direct else "Do NOT say no broker, direct builder or direct owner: the facts don't say so."}
- No person's name and no company, agency, builder, seller or YouTube channel name. Only verified facts.

HOOK label: choose type/angle/format different from these recent ones: {json.dumps(avoid['hooks'], ensure_ascii=False)}.
Format must not be "{avoid['last_format']}".

CAPTION: exactly this shape (keep the emojis, one fact per line, skip lines with no fact):
🏠 ₹<price> <BHK> <type> in <Area>, Coimbatore — would you visit this property?

<one short Thanglish hook line>

📍 <location>
🏠 <type>
📐 <land / built-up>
🧭 <facing>
🚗 <parking>
✅ <approval>
🏦 <loan, only if given>
💰 ₹<price>

📞 Site visit: {ch['phone']}

#CoimbatoreProperty #<Area>Property #CoimbatoreRealEstate
(exactly 3 hashtags in the whole caption; <Area> is one word, no spaces)

Return JSON only:
{{"voice_text": "...", "turn1": "<exact pivot phrase as written in voice_text>", "turn1_label": "<2-4 word on-screen text, CAPS>",
 "turn2": "<exact pivot phrase>", "turn2_label": "<2-4 word on-screen text, CAPS>",
 "hook": {{"type": "...", "angle": "...", "format": "..."}}, "caption": "...",
 "yt_title": "<max 70 chars, ends with #Shorts>", "yt_description": "<facts, then 'Site visit / details: {ch['phone']}', then #Shorts and 4 tags>",
 "short": {{"location": "...", "bhk": "...", "type": "...", "price": "..."}}}}
{feedback}"""


def call_gemini(prompt: str) -> dict:
    key = os.environ["GEMINI_API_KEY"].strip()
    models = [os.environ.get("AUTOPOST_SCRIPT_MODEL", "").strip() or "gemini-3.6-flash", "gemini-3.5-flash-lite"]
    last = ""
    for model in dict.fromkeys(models):
        r = None
        for wait in (0, 10, 30):  # the model is sometimes slow or busy: try three times
            time.sleep(wait)
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                    json={"contents": [{"parts": [{"text": prompt}]}],
                          "generationConfig": {"temperature": 0.95, "responseMimeType": "application/json"}},
                    timeout=240,
                )
            except requests.RequestException as exc:
                last = f"{model}: {exc}"
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"{model}: HTTP {r.status_code}"
                continue
            break
        if r is None or r.status_code in (429, 500, 502, 503, 504):
            continue
        if r.status_code == 404:
            last = f"{model}: 404"
            continue
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    raise RuntimeError(f"No Gemini model answered ({last})")


def check(out: dict, ch: dict, phone_words: str, avoid: dict, direct: bool) -> list[str]:
    problems = []
    v = out.get("voice_text", "")
    if not 380 <= len(v) <= 540:
        problems.append(f"voice_text is {len(v)} characters; it must be 400-500")
    if re.search(r"\d", v):
        problems.append("voice_text has digits; write numbers as words")
    if phone_words not in v:
        problems.append(f'voice_text must contain exactly "{phone_words}"')
    if not direct and re.search(r"broker|direct (builder|owner)", v, re.I):
        problems.append("voice_text says no broker / direct, but the facts don't say so")
    if re.search(r"[஀-௿]", v):
        problems.append("voice_text has Tamil script; use English letters only")
    for key, lo, hi in (("turn1", 60, 140), ("turn2", 140, 260)):
        phrase = (out.get(key) or "").strip()
        pos = v.find(phrase) if phrase else -1
        if pos < 0:
            problems.append(f"{key} phrase must appear exactly in voice_text")
        elif not lo <= pos <= hi:
            problems.append(f"{key} starts at character {pos}; it must start between {lo} and {hi}")
        if norm(phrase) in {norm(p) for p in avoid["pivots"]}:
            problems.append(f'{key} "{phrase}" was used recently; pick another')
    if BRAND.search(v) or BRAND.search(out.get("caption", "")):
        problems.append("don't name any company, agency or seller")
    if norm(out.get("turn1")) == norm(out.get("turn2")):
        problems.append("turn1 and turn2 must differ")
    if " ".join(v.split()[:4]) in avoid["openings"]:
        problems.append("the opening words repeat a recent video")
    cap = out.get("caption", "")
    if len(re.findall(r"#\w+", cap)) != 3:
        problems.append("caption must have exactly 3 hashtags")
    if ch["phone"] not in cap:
        problems.append(f"caption must show {ch['phone']}")
    if not (out.get("yt_title") or "").strip() or len(out.get("yt_title", "")) > 100:
        problems.append("yt_title missing or too long")
    return problems


def write(video_id: str, clip: Path | None, inbox: Path, batch: str, job_id: str = "", revision: int = 1,
          channel_slug: str = "", attempts: int = 4) -> Path:
    cfg = load_config()
    src = read_json(VIDEO_JOBS / f"{video_id}.json", None)
    if not src:
        raise RuntimeError(f"No property data for {video_id} in data/video_jobs")
    pending = inbox_jobs(inbox)
    day = now_ist().strftime("%Y%m%d")
    job_id = job_id or next_job_id(day, pending)
    slug = channel_slug or next_channel(cfg, pending)
    ch = channel(cfg, slug)
    phone_words = spoken_phone(ch["phone"])
    history = [j for j in recent_jobs(pending) if j.get("job_id") != job_id]
    avoid = avoid_lists(history, batch)
    prop = {"location": src.get("property_location"), **(src.get("property") or {}),
            "verified_facts": src.get("verified_facts")}
    direct = bool(DIRECT_WORDS.search(json.dumps(prop, ensure_ascii=False)))
    feedback, out = "", {}
    for attempt in range(1, attempts + 1):
        out = call_gemini(build_prompt(prop, ch, phone_words, avoid, direct, feedback))
        problems = check(out, ch, phone_words, avoid, direct)
        if not problems:
            break
        print(f"attempt {attempt}: " + "; ".join(problems))
        feedback = "\nYOUR LAST ANSWER BROKE THESE RULES, FIX THEM:\n- " + "\n- ".join(problems)
    else:
        raise RuntimeError("Gemini could not meet the script rules: " + "; ".join(problems))
    short = out.get("short") or {}
    job = {
        "job_id": job_id, "revision": revision, "batch": batch, "channel": slug,
        "voice_text": out["voice_text"].strip(),
        "turns": [{"at_text": out["turn1"].strip(), "text": (out.get("turn1_label") or "").strip()[:28]},
                  {"at_text": out["turn2"].strip(), "text": (out.get("turn2_label") or "").strip()[:28]}],
        "caption": out["caption"].strip(), "yt_title": out["yt_title"].strip(),
        "yt_description": (out.get("yt_description") or "").strip(),
        "hook": out.get("hook") or {},
        "property": {"location": short.get("location") or src.get("property_location"),
                     "bhk": short.get("bhk"), "type": short.get("type"), "price": short.get("price"),
                     "source": src.get("source_url")},
        "source": "telegram", "video_id": video_id, "written_by": "autopost/write_job.py",
    }
    folder = inbox / job_id
    folder.mkdir(parents=True, exist_ok=True)
    if clip:
        shutil.copyfile(clip, folder / "clip.mp4")
    write_json(folder / "job.json", job)
    print(json.dumps({"job_id": job_id, "channel": slug, "chars": len(job["voice_text"])}, ensure_ascii=False))
    return folder


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--video-id", required=True)
    ap.add_argument("--clip")
    ap.add_argument("--inbox", default="autopost/inbox")
    ap.add_argument("--batch", required=True)
    ap.add_argument("--job-id", default="")
    ap.add_argument("--revision", type=int, default=1)
    ap.add_argument("--channel", default="")
    a = ap.parse_args()
    write(a.video_id, Path(a.clip) if a.clip else None, Path(a.inbox), a.batch, a.job_id, a.revision, a.channel)


if __name__ == "__main__":
    main()
