"""Read-only check that a channel's YouTube token works and belongs to the right channel.

  python autopost/tools/check_youtube.py --channel veeducbe7
Writes autopost/test/youtube_check.json with the channel title, handle and id (no upload).
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import channel, env, load_config  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--channel", required=True)
    ap.add_argument("--out", default="autopost/test/youtube_check.json")
    a = ap.parse_args()
    result = {"channel": a.channel}
    try:
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        ch = channel(load_config(), a.channel)
        creds = Credentials(token=None, refresh_token=env(ch["yt_refresh_token_secret"]),
                            token_uri="https://oauth2.googleapis.com/token",
                            client_id=env(ch.get("yt_client_id_secret", "YOUTUBE_CLIENT_ID")),
                            client_secret=env(ch.get("yt_client_secret_secret", "YOUTUBE_CLIENT_SECRET")))
        yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        items = yt.channels().list(part="snippet,status", mine=True).execute().get("items", [])
        result["channels"] = [{"id": i["id"], "title": i["snippet"]["title"], "handle": i["snippet"].get("customUrl"),
                               "long_uploads": i.get("status", {}).get("longUploadsStatus")} for i in items]
        result["ok"] = bool(items)
    except Exception as exc:
        result["ok"] = False
        result["error"] = str(exc)[:1500]
    # read-only Instagram check: which account do this channel's Meta secrets point to?
    try:
        import requests

        ch = channel(load_config(), a.channel)
        token, ig = env(ch["meta_token_secret"]), (ch.get("ig_user_id") or env(ch["ig_user_id_secret"]))
        r = requests.get(f"https://graph.facebook.com/v26.0/{ig}", params={"fields": "username,name", "access_token": token}, timeout=30)
        result["instagram"] = r.json() if r.ok else {"error": r.text[:500]}
        lim = requests.get(f"https://graph.facebook.com/v26.0/{ig}/content_publishing_limit",
                           params={"fields": "quota_usage", "access_token": token}, timeout=30)
        result["instagram_can_publish"] = lim.ok
        if not lim.ok:
            result["instagram_publish_error"] = lim.text[:500]
    except Exception as exc:
        result["instagram"] = {"error": str(exc)[:500]}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
