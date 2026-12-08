"""Post one test video to one channel's Instagram and record the result.

  python autopost/tools/test_post.py --channel veeducbe7 --video autopost/test/test.mp4 --caption "..."
Writes autopost/test/result.json (permalink or error).
"""
import argparse
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import channel, load_config, r2_bucket, r2_client  # noqa: E402
from post import post_instagram  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--caption", required=True)
    ap.add_argument("--out", default="autopost/test/result.json")
    a = ap.parse_args()
    result = {"channel": a.channel}
    key = f"autopost/test/{a.channel}.mp4"
    s3, bucket = None, None
    try:
        ch = channel(load_config(), a.channel)
        s3, bucket = r2_client(), r2_bucket()
        s3.upload_file(a.video, bucket, key, ExtraArgs={"ContentType": "video/mp4"})
        url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600)
        result["instagram"] = post_instagram(ch, url, a.caption)
        result["ok"] = True
    except Exception as exc:
        traceback.print_exc()
        result["ok"] = False
        result["error"] = str(exc)[:2000]
    finally:
        if s3 is not None:
            try:
                s3.delete_object(Bucket=bucket, Key=key)
            except Exception:
                pass
    Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
