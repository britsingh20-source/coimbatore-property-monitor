"""Publish one manually supplied video to the real-estate Instagram as a Reel and a Story.

Usage: python manual_ig_publish.py data/manual_publish/<slug>
The folder must hold video.mp4 and caption.txt. Results go to result.json;
if result.json already records a platform as published, it is skipped (no duplicates).
"""
import json
import os
import sys
import time
from pathlib import Path

import requests

from meta_publisher import GRAPH, upload_to_r2, publish_instagram_reel, verify_instagram_media, _response_json

EXPECTED_USERNAME = os.environ.get("EXPECTED_IG_USERNAME", "smartbuycart7").lower()


def publish_story(video_url: str, token: str, ig_user_id: str) -> dict:
    created = _response_json(requests.post(f"{GRAPH}/{ig_user_id}/media", data={"media_type": "STORIES", "video_url": video_url, "access_token": token}, timeout=60))
    creation_id = str(created.get("id") or "")
    if not creation_id:
        raise RuntimeError("Story container did not return an id")
    for _ in range(40):
        last = _response_json(requests.get(f"{GRAPH}/{creation_id}", params={"fields": "status_code,status", "access_token": token}, timeout=30))
        code = str(last.get("status_code", "")).upper()
        if code == "FINISHED":
            break
        if code in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"Story container failed: {json.dumps(last)}")
        time.sleep(8)
    else:
        raise RuntimeError("Story container did not finish processing")
    result = _response_json(requests.post(f"{GRAPH}/{ig_user_id}/media_publish", data={"creation_id": creation_id, "access_token": token}, timeout=60))
    media_id = str(result.get("id") or "")
    if not media_id:
        raise RuntimeError(f"Story publish not confirmed: {json.dumps(result)}")
    return {"creation_id": creation_id, "media_id": media_id, "verification": verify_instagram_media(media_id, token, "STORY", "real_estate")}


def main() -> None:
    folder = Path(sys.argv[1])
    out = folder / "result.json"
    result = json.loads(out.read_text()) if out.exists() else {}
    token = os.environ["META_PAGE_ACCESS_TOKEN"].strip()
    ig_user_id = os.environ["META_IG_USER_ID"].strip()

    account = _response_json(requests.get(f"{GRAPH}/{ig_user_id}", params={"fields": "id,username", "access_token": token}, timeout=30))
    username = str(account.get("username", ""))
    result["account"] = username
    if username.lower() != EXPECTED_USERNAME:
        result["error"] = f"Refused: configured Instagram is @{username}, expected @{EXPECTED_USERNAME}"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        raise SystemExit(result["error"])

    caption = (folder / "caption.txt").read_text(encoding="utf-8").strip()
    _, url = upload_to_r2(folder / "video.mp4", f"manual-{folder.name}")
    errors = {}
    if not result.get("reel", {}).get("media_id"):
        try:
            result["reel"] = publish_instagram_reel(url, caption, "real_estate")
        except Exception as e:
            errors["reel"] = str(e)
    if not result.get("story", {}).get("media_id"):
        try:
            result["story"] = publish_story(url, token, ig_user_id)
        except Exception as e:
            errors["story"] = str(e)
    result["errors"] = errors
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
