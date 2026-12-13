"""Check the Instagram Audio API end to end WITHOUT publishing: pick a trending song, create a Reel
container with audio_configuration, wait for FINISHED, then stop (the container is never published).

  python autopost/tools/test_audio.py <channel-slug> <video.mp4>
"""
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import channel, env, load_config, r2_bucket, r2_client  # noqa: E402
from post import GRAPH, meta, pick_trending_audio  # noqa: E402


def main() -> None:
    slug, video = sys.argv[1], sys.argv[2]
    cfg = load_config()
    ch = channel(cfg, slug)
    acfg = cfg["trending_audio"]
    out = {"channel": slug}
    audio = pick_trending_audio(ch, acfg)
    out["audio"] = audio
    s3, bucket = r2_client(), r2_bucket()
    key = "autopost/test/audio-check.mp4"
    s3.upload_file(video, bucket, key, ExtraArgs={"ContentType": "video/mp4"})
    url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600)
    token, ig = env(ch["meta_token_secret"]), (ch.get("ig_user_id") or env(ch["ig_user_id_secret"]))
    data = {"media_type": "REELS", "video_url": url, "caption": "audio check (not published)", "access_token": token,
            "audio_configuration": json.dumps({"audio_id": audio["audio_id"], "audio_volume": int(sys.argv[3]) if len(sys.argv) > 3 else acfg.get("volume", 6),
                                               "video_volume": 100, "should_loop_audio": True})}
    try:
        c = meta(requests.post(f"{GRAPH}/{ig}/media", data=data, timeout=60))
        out["container"] = "created"
        for _ in range(30):
            st = meta(requests.get(f"{GRAPH}/{c['id']}", params={"fields": "status_code,status", "access_token": token},
                                   timeout=30))
            out["status"] = st
            if str(st.get("status_code")).upper() in {"FINISHED", "ERROR", "EXPIRED"}:
                break
            time.sleep(8)
    except Exception as exc:
        out["error"] = str(exc)[:1500]
    finally:
        s3.delete_object(Bucket=bucket, Key=key)
    Path("autopost/test/audio_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
