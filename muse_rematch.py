"""Re-run Muse matching for a Telegram video already in R2 (e.g. one that arrived without a VIDEO_ID).

python muse_rematch.py --r2-key social-ready/telegram-XXXX.mp4 [--video-id ID]
Copies it to muse-inbox/<VIDEO_ID>.mp4 and records it in data/telegram_ingest_state.json,
so the scheduled Claude voiceover check picks it up. Never publishes anything.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from telegram_r2_ingest import MUSE_PREFIX, QUEUE_PATH, STATE_PATH, _r2
from muse_match import match


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--r2-key", required=True)
    ap.add_argument("--video-id", default="")
    a = ap.parse_args()
    bucket = os.environ["R2_BUCKET_NAME"]
    client = _r2()
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    content = client.get_object(Bucket=bucket, Key=a.r2_key)["Body"].read()
    video_id, details = a.video_id.strip(), {"by": "manual_video_id"}
    if not video_id:
        pending = [p["video_id"] for p in queue.get("prompts", [])
                   if p.get("status") == "pending_mobile_upload" and p.get("video_id")]
        video_id, details = match(content, queue, pending)
        print(f"Match result: {details}")
        if not video_id:
            raise SystemExit("Not confident enough. Re-run with --video-id.")
    new_key = f"{MUSE_PREFIX.rstrip('/')}/{video_id}.mp4"
    client.copy_object(Bucket=bucket, Key=new_key, CopySource={"Bucket": bucket, "Key": a.r2_key},
                       ContentType="video/mp4", MetadataDirective="REPLACE")
    now = datetime.now(timezone.utc).isoformat()
    unique_id = next((u for u, f in state.get("files", {}).items() if f.get("r2_key") == a.r2_key),
                     f"rematch-{Path(a.r2_key).stem}")
    state.setdefault("files", {})[unique_id] = {
        **state["files"].get(unique_id, {}),
        "status": "uploaded_exact_video_id", "video_id": video_id, "r2_key": new_key,
        "previous_r2_key": a.r2_key, "paired_by": "muse_rematch", "match": details, "paired_at": now,
    }
    prompt = next((p for p in queue.get("prompts", []) if p.get("video_id") == video_id), None)
    if prompt is not None:
        prompt.update({"status": "assigned_to_r2_upload", "r2_key": new_key, "uploaded_at": now})
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    QUEUE_PATH.write_text(json.dumps(queue, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{a.r2_key} -> {new_key} (VIDEO_ID {video_id})")


if __name__ == "__main__":
    main()
