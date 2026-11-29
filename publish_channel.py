"""Publish one video to one named property channel.

Usage:
  python publish_channel.py inbox/<slug> --result out.json [--dry-run]

The folder holds:
  video.mp4
  post.json  ->  {
      "channel": "<key in config/publish_channels.json>",
      "caption": "Instagram caption with hashtags",
      "youtube_title": "...",            (optional; YouTube skipped if missing)
      "youtube_description": "...",      (optional)
      "targets": ["instagram_reel", "instagram_story", "youtube_short"]
  }

Tokens come from the environment (the channel's GitHub Environment secrets):
  META_PAGE_ACCESS_TOKEN, META_IG_USER_ID,
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN,
  R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET_NAME

Safety: before posting anywhere, the Instagram username and YouTube channel id the
tokens belong to must match config/publish_channels.json. Otherwise that platform is refused.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

import requests

GRAPH = f"https://graph.facebook.com/{os.environ.get('META_GRAPH_VERSION', 'v23.0')}"
VALID_TARGETS = {"instagram_reel", "instagram_story", "youtube_short"}


def env(name: str) -> str:
    return os.environ.get(name, "").strip()


def meta_json(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:500]}
    if not resp.ok:
        raise RuntimeError(f"Meta HTTP {resp.status_code}: {json.dumps(data)[:800]}")
    return data


def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    s = data["streams"][0]
    return {"width": int(s["width"]), "height": int(s["height"]), "duration": float(data["format"]["duration"])}


def upload_to_r2(video: Path, key: str) -> str:
    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=f"https://{env('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com",
        aws_access_key_id=env("R2_ACCESS_KEY_ID"),
        aws_secret_access_key=env("R2_SECRET_ACCESS_KEY"),
        region_name="auto",
    )
    client.upload_file(str(video), env("R2_BUCKET_NAME"), key, ExtraArgs={"ContentType": "video/mp4"})
    return client.generate_presigned_url("get_object", Params={"Bucket": env("R2_BUCKET_NAME"), "Key": key}, ExpiresIn=21600)


# ---------- Instagram ----------

def instagram_username() -> str:
    data = meta_json(requests.get(f"{GRAPH}/{env('META_IG_USER_ID')}",
                                  params={"fields": "id,username", "access_token": env("META_PAGE_ACCESS_TOKEN")}, timeout=30))
    return str(data.get("username", ""))


def instagram_publish(video_url: str, media_type: str, caption: str | None) -> dict:
    token, ig = env("META_PAGE_ACCESS_TOKEN"), env("META_IG_USER_ID")
    payload = {"media_type": media_type, "video_url": video_url, "access_token": token}
    if media_type == "REELS":
        payload.update({"caption": caption or "", "share_to_feed": "true", "thumb_offset": "2000"})
    creation_id = str(meta_json(requests.post(f"{GRAPH}/{ig}/media", data=payload, timeout=60)).get("id") or "")
    if not creation_id:
        raise RuntimeError("Instagram container did not return an id")
    for _ in range(45):
        st = meta_json(requests.get(f"{GRAPH}/{creation_id}", params={"fields": "status_code,status", "access_token": token}, timeout=30))
        code = str(st.get("status_code", "")).upper()
        if code == "FINISHED":
            break
        if code in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"Instagram processing failed: {json.dumps(st)}")
        time.sleep(8)
    else:
        raise RuntimeError("Instagram processing timed out")
    media_id = str(meta_json(requests.post(f"{GRAPH}/{ig}/media_publish",
                                           data={"creation_id": creation_id, "access_token": token}, timeout=60)).get("id") or "")
    if not media_id:
        raise RuntimeError("Instagram publish not confirmed")
    for attempt in range(5):
        try:
            info = meta_json(requests.get(f"{GRAPH}/{media_id}",
                                          params={"fields": "id,media_product_type,permalink,timestamp", "access_token": token}, timeout=30))
            return {"media_id": media_id, "permalink": info.get("permalink"), "type": info.get("media_product_type")}
        except Exception:
            time.sleep(5 * (attempt + 1))
    return {"media_id": media_id, "permalink": None, "note": "published; permalink lookup failed"}


# ---------- YouTube ----------

def youtube_client():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=env("YOUTUBE_REFRESH_TOKEN"),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=env("YOUTUBE_CLIENT_ID"),
        client_secret=env("YOUTUBE_CLIENT_SECRET"),
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def youtube_channel_id(yt) -> str:
    items = yt.channels().list(part="id,snippet", mine=True).execute().get("items", [])
    return items[0]["id"] if items else ""


def youtube_publish(yt, video: Path, title: str, description: str) -> dict:
    from googleapiclient.http import MediaFileUpload

    title = title.strip()
    if "#shorts" not in title.lower() and len(title) <= 92:
        title = f"{title} #Shorts"
    req = yt.videos().insert(
        part="snippet,status",
        body={
            "snippet": {"title": title[:100], "description": description, "categoryId": "22",
                        "tags": ["Shorts", "Coimbatore Real Estate", "Coimbatore Property", "House For Sale"]},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
        },
        media_body=MediaFileUpload(str(video), mimetype="video/mp4", resumable=True),
    )
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp.get("id")
    return {"video_id": vid, "url": f"https://youtube.com/shorts/{vid}"}


# ---------- main ----------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--result", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    folder = Path(args.folder)
    post = json.loads((folder / "post.json").read_text(encoding="utf-8"))
    channels = json.loads(Path("config/publish_channels.json").read_text(encoding="utf-8"))["channels"]
    key = post["channel"]
    if key not in channels:
        raise SystemExit(f"Unknown channel '{key}'. Known: {', '.join(channels)}")
    ch = channels[key]
    targets = [t for t in post.get("targets", ["instagram_reel", "instagram_story", "youtube_short"])]
    bad = set(targets) - VALID_TARGETS
    if bad:
        raise SystemExit(f"Unknown targets: {sorted(bad)}")

    video = folder / "video.mp4"
    info = probe(video)
    args.dry_run = args.dry_run or bool(post.get("dry_run"))
    result: dict = {"slug": folder.name, "channel": key, "dry_run": args.dry_run, "video": info, "platforms": {}, "errors": {}}

    def fail(platform: str, msg: str) -> None:
        result["errors"][platform] = msg

    # Instagram identity check
    ig_targets = [t for t in targets if t.startswith("instagram")]
    ig_ok = False
    if ig_targets:
        if not (env("META_PAGE_ACCESS_TOKEN") and env("META_IG_USER_ID")):
            for t in ig_targets:
                fail(t, "Instagram secrets missing for this channel")
        else:
            try:
                user = instagram_username()
                result["instagram_account"] = user
                if user.lower() != ch["instagram_username"].lower():
                    for t in ig_targets:
                        fail(t, f"Refused: token is for @{user}, channel expects @{ch['instagram_username']}")
                else:
                    ig_ok = True
            except Exception as e:
                for t in ig_targets:
                    fail(t, f"Instagram check failed: {e}")

    # YouTube identity check
    yt = None
    if "youtube_short" in targets:
        if not post.get("youtube_title"):
            fail("youtube_short", "No youtube_title in post.json")
        elif not ch.get("youtube_channel_id"):
            fail("youtube_short", "youtube_channel_id not set for this channel in config/publish_channels.json")
        elif not all(env(n) for n in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")):
            fail("youtube_short", "YouTube secrets missing for this channel")
        elif info["height"] <= info["width"] or info["duration"] > 180:
            fail("youtube_short", f"Not a Short: {info['width']}x{info['height']}, {info['duration']:.0f}s (needs vertical, up to 3 min)")
        else:
            try:
                yt = youtube_client()
                cid = youtube_channel_id(yt)
                result["youtube_channel"] = cid
                if cid != ch["youtube_channel_id"]:
                    fail("youtube_short", f"Refused: token is for channel {cid}, expected {ch['youtube_channel_id']}")
                    yt = None
            except Exception as e:
                fail("youtube_short", f"YouTube check failed (token needs youtube.upload + youtube.readonly): {e}")
                yt = None

    if args.dry_run:
        result["would_publish"] = [t for t in targets if t not in result["errors"]]
    else:
        url = None
        if ig_ok:
            try:
                url = upload_to_r2(video, f"channel-publish/{key}/{folder.name}.mp4")
            except Exception as e:
                for t in ig_targets:
                    fail(t, f"R2 upload failed: {e}")
        if url and "instagram_reel" in targets:
            try:
                result["platforms"]["instagram_reel"] = instagram_publish(url, "REELS", post["caption"])
            except Exception as e:
                fail("instagram_reel", str(e))
        if url and "instagram_story" in targets:
            try:
                result["platforms"]["instagram_story"] = instagram_publish(url, "STORIES", None)
            except Exception as e:
                fail("instagram_story", str(e))
        if yt is not None:
            try:
                result["platforms"]["youtube_short"] = youtube_publish(yt, video, post["youtube_title"], post.get("youtube_description", post["caption"]))
            except Exception as e:
                fail("youtube_short", str(e))

    Path(args.result).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    import sys
    import traceback

    try:
        main()
    except BaseException as exc:  # always leave a readable result for the record job
        if isinstance(exc, SystemExit) and exc.code in (0, None):
            raise
        out = sys.argv[sys.argv.index("--result") + 1] if "--result" in sys.argv else "result.json"
        Path(out).write_text(json.dumps({"crash": str(exc), "trace": traceback.format_exc()[-1500:]}, indent=2), encoding="utf-8")
        raise
