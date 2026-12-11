"""Telegram side of the autopost: clip in, preview out, approve with a tap.

  intake  - a clip Bright sent to the bot (reply to the prompt message, or after VIDEO_ID) becomes an autopost job:
            download the MP4, find its property, write job.json with write_job.py into the batch inbox.
  notify  - after a render, send each Telegram-made preview back to the chat with Approve / New voice / Skip buttons.
  action  - apply a button press: approve (same as approving in chat), rewrite (new script, new revision) or skip.

Nothing here posts anything. Posting stays with autopost-post.yml, which only posts jobs whose status is "approved".
Env: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (and GEMINI_API_KEY for intake/rewrite).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_config, channel, read_json, write_json  # noqa: E402
import write_job  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
QUEUE = REPO / "data" / "telegram_prompt_queue.json"
MAX_BYTES = 20 * 1024 * 1024  # Telegram bots can download up to 20 MB
VID = re.compile(r"(?:video[\s_-]*id)\s*[:=\-]?\s*([A-Za-z0-9_-]{11})", re.I)


def tg(method: str, files=None, **data) -> dict:
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", data=data, files=files, timeout=180)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {r.status_code} {str(body)[:300]}")
    return body["result"]


def say(text: str, **extra) -> None:
    try:
        tg("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=text, **extra)
    except Exception as exc:  # a failed note must never stop the pipeline
        print(f"note not sent: {exc}")


def find_video_id(message: dict, hinted: str, queue: dict) -> str:
    """Caption VIDEO_ID > id paired by the worker > the prompt message the clip replies to."""
    for text in (message.get("caption") or "", hinted or ""):
        m = VID.search(text) or re.fullmatch(r"\s*([A-Za-z0-9_-]{11})\s*", text)
        if m:
            return m.group(1)
    reply = message.get("reply_to_message") or {}
    if reply:
        for item in queue.get("prompts", []):
            if item.get("prompt_message_id") == reply.get("message_id") and item.get("video_id"):
                return item["video_id"]
        m = VID.search(reply.get("caption") or reply.get("text") or "")
        if m:
            return m.group(1)
        doc_name = (reply.get("document") or {}).get("file_name", "")
        m = re.search(r"([A-Za-z0-9_-]{11})", doc_name)
        if m and (REPO / "data" / "video_jobs" / f"{m.group(1)}.json").exists():
            return m.group(1)
    return ""


def intake(update_path: Path, inbox: Path, batch: str, hinted: str) -> int:
    update = json.loads(update_path.read_text(encoding="utf-8"))
    message = update.get("message") or update.get("edited_message") or {}
    media = message.get("video") or message.get("document") or {}
    if not media.get("file_id"):
        print("no video in this update")
        return 0
    queue = read_json(QUEUE, {"prompts": []})
    video_id = find_video_id(message, hinted, queue)
    if not video_id or not (REPO / "data" / "video_jobs" / f"{video_id}.json").exists():
        say("⚠️ I couldn't tell which property this clip is for. Reply to the property's prompt message with the clip, "
            "or send VIDEO_ID: <id> first. Nothing was made or posted.")
        return 1
    if int(media.get("file_size") or 0) > MAX_BYTES:
        say(f"⚠️ This clip is over 20 MB, so the bot can't download it ({video_id}). Nothing was made or posted.")
        return 1
    done = [read_json(p, {}) for p in (REPO / "autopost" / "state" / "jobs").glob("*.json")]
    done += write_job.inbox_jobs(inbox)
    def same(j: dict) -> bool:
        return j.get("video_id") == video_id or video_id in str((j.get("property") or {}).get("source") or "")
    if any(same(j) and j.get("status") != "rejected" for j in done):
        say(f"ℹ️ {video_id} already has a reel job, so I skipped this copy. Nothing was posted.")
        return 0
    info = tg("getFile", file_id=media["file_id"])
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    clip = Path("/tmp") / f"{video_id}.mp4"
    with requests.get(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", stream=True, timeout=180) as r:
        r.raise_for_status()
        with clip.open("wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    folder = write_job.write(video_id, clip, inbox, batch)
    job = read_json(folder / "job.json", {})
    for item in queue.get("prompts", []):
        if item.get("video_id") == video_id and item.get("status") == "pending_mobile_upload":
            item["status"] = "autopost_job_created"
            item["autopost_job_id"] = job["job_id"]
            item["clip_received_at"] = datetime.now(timezone.utc).isoformat()
    write_json(QUEUE, queue)
    name = channel(load_config(), job["channel"])["name"]
    say(f"✅ Clip received for {job['property'].get('location') or video_id}. Voice written for {name}. "
        "The preview comes here in about 10 minutes. Nothing posts until you tap Approve.")
    return 0


def notify(inbox: Path, main_root: Path) -> None:
    jobs_dir = main_root / "autopost" / "state" / "jobs"
    names = {c["slug"]: c["name"] for c in load_config()["channels"]}
    for job_file in sorted(inbox.glob("*/job.json")):
        job = read_json(job_file, {})
        if job.get("source") != "telegram":
            continue
        state_path = jobs_dir / f"{job['job_id']}.json"
        state = read_json(state_path, {})
        rev = int(job.get("revision", 1))
        if state.get("rendered_revision") != rev or state.get("telegram_sent_revision") == rev:
            continue
        jid = job["job_id"]
        if state.get("status") == "failed":
            say(f"⚠️ The edit for {jid} failed: {(state.get('error') or '')[:200]}. Nothing was posted.",
                reply_markup=json.dumps({"inline_keyboard": [[{"text": "🔁 Try a new voice", "callback_data": f"rw:{jid}"}]]}))
        elif state.get("status") == "preview_ready" and (job_file.parent / "preview.mp4").exists():
            hook = job["voice_text"].split("!")[0].split("?")[0][:90]
            caption = (f"🎬 {jid} · {names.get(job['channel'], job['channel'])} · "
                       f"{(state.get('render') or {}).get('video_seconds', '?')} s\n"
                       f"{job['property'].get('location', '')} · {job['property'].get('price', '')}\n"
                       f"Hook: {hook}\n\nApprove to queue it for the next free slot.")
            keyboard = {"inline_keyboard": [[{"text": "✅ Approve", "callback_data": f"ap:{jid}:{rev}"},
                                             {"text": "🔁 New voice", "callback_data": f"rw:{jid}"},
                                             {"text": "❌ Skip", "callback_data": f"sk:{jid}"}]]}
            with (job_file.parent / "preview.mp4").open("rb") as fh:
                tg("sendVideo", files={"video": ("preview.mp4", fh, "video/mp4")},
                   chat_id=os.environ["TELEGRAM_CHAT_ID"], caption=caption[:1000],
                   supports_streaming="true", reply_markup=json.dumps(keyboard))
        else:
            continue
        state["telegram_sent_revision"] = rev
        write_json(state_path, state)


def action(kind: str, job_id: str, revision: str, main_root: Path, inbox: Path) -> str:
    """Returns 'render' when the batch branch changed and needs a new render."""
    state_path = main_root / "autopost" / "state" / "jobs" / f"{job_id}.json"
    state = read_json(state_path, {})
    if not state:
        say(f"⚠️ I can't find job {job_id}.")
        return ""
    if kind == "ap":
        if state.get("status") != "preview_ready":
            say(f"ℹ️ {job_id} is {state.get('status')}, so I left it as it is.")
            return ""
        if revision and str(state.get("rendered_revision")) != str(revision):
            say(f"ℹ️ That button was for an older preview of {job_id}. Use the newest preview.")
            return ""
        state.update({"status": "approved", "approved_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      "approved_revision": state.get("rendered_revision"), "approved_via": "telegram"})
        write_json(state_path, state)
        slots = ", ".join(load_config()["slots"])
        say(f"✅ {job_id} approved. It posts in the next free slot ({slots} IST), one reel per channel a day.")
        return ""
    if kind == "sk":
        if state.get("status") in {"posted", "posting", "partial"}:
            say(f"ℹ️ {job_id} already went out, so skip does nothing now.")
            return ""
        state["status"] = "rejected"
        write_json(state_path, state)
        say(f"❌ {job_id} skipped. It won't post.")
        return ""
    if kind == "rw":
        if state.get("status") in {"posted", "posting", "partial", "approved"}:
            say(f"ℹ️ {job_id} is already {state.get('status')}, so I didn't rewrite it.")
            return ""
        job_file = inbox / job_id / "job.json"
        job = read_json(job_file, {})
        if not job.get("video_id"):
            say(f"⚠️ {job_id} wasn't made from Telegram, so ask for changes in the Claude chat.")
            return ""
        write_job.write(job["video_id"], None, inbox, job["batch"], job_id, int(job.get("revision", 1)) + 1, job["channel"])
        say(f"🔁 New voice written for {job_id}. A new preview comes here in about 10 minutes.")
        return "render"
    return ""


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("intake")
    i.add_argument("--update", required=True)
    i.add_argument("--inbox", required=True)
    i.add_argument("--batch", required=True)
    i.add_argument("--video-id", default="")
    n = sub.add_parser("notify")
    n.add_argument("--inbox", required=True)
    n.add_argument("--main-root", required=True)
    a = sub.add_parser("action")
    a.add_argument("--kind", required=True, choices=["ap", "rw", "sk"])
    a.add_argument("--job-id", required=True)
    a.add_argument("--revision", default="")
    a.add_argument("--main-root", required=True)
    a.add_argument("--inbox", required=True)
    args = ap.parse_args()
    if args.cmd == "intake":
        sys.exit(intake(Path(args.update), Path(args.inbox), args.batch, args.video_id))
    if args.cmd == "notify":
        notify(Path(args.inbox), Path(args.main_root))
    else:
        out = action(args.kind, args.job_id, args.revision, Path(args.main_root), Path(args.inbox))
        if out and os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
                fh.write(f"next={out}\n")


if __name__ == "__main__":
    main()
