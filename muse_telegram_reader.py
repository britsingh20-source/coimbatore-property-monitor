"""Pick up Muse's muted property videos from Bright's Telegram bot chat.

Muse delivers each video THROUGH Bright's bot, so the bot itself can never see it (Telegram never sends a bot
its own messages). This reads the bot chat as Bright's own Telegram account (Telethon user session), only
that one chat, and only messages sent by the bot that carry a video and a Muse caption
("... | Video ID: <uuid> | muted - awaiting visual approval").

Each new video is matched to its prompt from the caption (muse_match.match_caption), saved to R2
muse-inbox/<VIDEO_ID>.mp4 and recorded in data/telegram_ingest_state.json with status uploaded_exact_video_id.
The scheduled Claude voiceover check then writes the script and makes Bright's ElevenLabs voice. Nothing is
ever published from here. Unmatched videos are saved with status uploaded_awaiting_video_id.

Secrets: TG_API_ID, TG_API_HASH (my.telegram.org), TELEGRAM_BOT_TOKEN (to know the bot's id), R2_*, GEMINI_API_KEY.
The user session string lives only in the private R2 object secrets/telegram_user_session.txt
(written by telegram_user_login.py), never in the repo or logs.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from telegram_r2_ingest import MUSE_PREFIX, QUEUE_PATH, STATE_PATH, _r2

SESSION_KEY = "secrets/telegram_user_session.txt"
READER_STATE = Path("data/muse_telegram_reader_state.json")
MUSE_CAPTION = re.compile(r"muted|awaiting visual approval|video\s*id", re.I)
LOOKBACK = int(os.environ.get("MUSE_READER_LOOKBACK", "200"))


def _load(path: Path, default: dict) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _save(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", text).strip("-")[:60] or "video"


async def run() -> int:
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from muse_match import match_caption

    bucket = os.environ["R2_BUCKET_NAME"]
    r2 = _r2()
    try:
        session = r2.get_object(Bucket=bucket, Key=SESSION_KEY)["Body"].read().decode().strip()
    except Exception:
        print("No Telegram user session yet. Run the 'Telegram - log in reader' workflow first.")
        return 0
    bot_id = int(os.environ["TELEGRAM_BOT_TOKEN"].split(":", 1)[0])
    reader = _load(READER_STATE, {"done": {}})
    state = _load(STATE_PATH, {"files": {}})
    queue = _load(QUEUE_PATH, {"prompts": []})
    pending = [p["video_id"] for p in queue.get("prompts", [])
               if p.get("status") == "pending_mobile_upload" and p.get("video_id")]
    picked = 0
    client = TelegramClient(StringSession(session), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"])
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise SystemExit("Telegram user session is no longer valid. Run the login workflow again.")
        bot = None
        bots = []
        name_hint = os.environ.get("MUSE_BOT_NAME", "coimbatore property").lower()
        total = 0
        async for dialog in client.iter_dialogs(limit=1000):  # a fresh session must see the chat in dialogs first
            total += 1
            ent = dialog.entity
            if getattr(ent, "bot", False):
                bots.append(ent)
                print(f"bot chat: {ent.id} @{ent.username} {dialog.name!r}")
            if getattr(ent, "id", None) == bot_id:
                bot = ent
        print(f"dialogs scanned: {total}, bot chats found: {len(bots)}")
        if bot is None:
            named = [b for b in bots if name_hint in (f"{b.first_name or ''} {b.username or ''}").lower()]
            if len(named) == 1:
                bot = named[0]
        if bot is None:
            raise SystemExit(f"Bot chat {bot_id} not found in this account's chats")
        bot_id = bot.id
        async for msg in client.iter_messages(bot, limit=LOOKBACK):
            key = str(msg.id)
            if key in reader["done"] or msg.sender_id != bot_id or not (msg.video or msg.document):
                continue
            caption = (msg.message or "").strip()
            if not MUSE_CAPTION.search(caption):
                continue
            mime = getattr(getattr(msg, "document", None), "mime_type", "") or ""
            if not (msg.video or mime.startswith("video/")):
                continue
            video_id, details = "", {}
            try:
                video_id, details = match_caption(caption, queue, pending)
            except Exception as error:
                details = {"error": str(error)[:300]}
            data = await client.download_media(msg, file=bytes)
            muse_ref = (re.search(r"video\s*id[:\s]*([0-9a-f-]{8,})", caption, re.I) or [None, ""])[1]
            name = video_id or f"unmatched-{_slug(muse_ref or key)}"
            r2_key = f"{MUSE_PREFIX.rstrip('/')}/{name}.mp4"
            r2.put_object(Bucket=bucket, Key=r2_key, Body=data, ContentType="video/mp4")
            now = datetime.now(timezone.utc).isoformat()
            channel_hint = (re.search(r"@([A-Za-z0-9_.]+)", caption) or [None, ""])[1]
            state.setdefault("files", {})[f"muse-tg-{key}"] = {
                "status": "uploaded_exact_video_id" if video_id else "uploaded_awaiting_video_id",
                "video_id": video_id, "r2_key": r2_key, "size": len(data), "uploaded_at": now,
                "paired_by": "muse_caption_match" if video_id else "", "match": details,
                "muse_caption": caption, "muse_ref": muse_ref, "muse_channel_hint": channel_hint,
                "telegram_message_id": msg.id, "telegram_date": msg.date.isoformat(),
            }
            if video_id:
                for p in queue.get("prompts", []):
                    if p.get("video_id") == video_id:
                        p.update({"status": "assigned_to_r2_upload", "r2_key": r2_key, "uploaded_at": now})
                pending = [v for v in pending if v != video_id]
            reader["done"][key] = {"r2_key": r2_key, "video_id": video_id, "at": now}
            picked += 1
            print(f"Muse message {msg.id} -> {r2_key} ({'matched ' + video_id if video_id else 'unmatched'})")
    finally:
        await client.disconnect()
    _save(READER_STATE, reader)
    _save(STATE_PATH, state)
    _save(QUEUE_PATH, queue)
    print(f"Muse reader done: {picked} new video(s)")
    return picked


if __name__ == "__main__":
    asyncio.run(run())
