"""Read-only: comments on SmartBuyCart7 reels (who, text, time) -> autopost/test/ig/comments_<slug>.json"""
import json, os, sys
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import load_config  # noqa: E402
G = "https://graph.facebook.com/v26.0"
OUT = Path("autopost/test/ig"); OUT.mkdir(parents=True, exist_ok=True)
for ch in load_config()["channels"]:
    if ch["slug"] != "smartbuycart7":
        continue
    tok = os.environ.get(ch["meta_token_secret"], ""); ig = ch.get("ig_user_id") or os.environ.get(ch["ig_user_id_secret"], "")
    media = requests.get(f"{G}/{ig}/media", params={"fields": "id,timestamp,comments_count,like_count", "limit": 100, "access_token": tok}, timeout=60).json().get("data", [])
    res = {}
    for m in media:
        if not m.get("comments_count"):
            continue
        rows, url, p = [], f"{G}/{m['id']}/comments", {"fields": "username,text,timestamp,like_count,replies{username,text,timestamp}", "limit": 50, "access_token": tok}
        while url and len(rows) < 500:
            d = requests.get(url, params=p, timeout=60).json()
            if "data" not in d:
                rows.append({"_error": d.get("error", d)}); break
            rows += d["data"]; url = d.get("paging", {}).get("next"); p = None
        res[m["id"]] = {"timestamp": m["timestamp"], "comments_count": m["comments_count"], "likes": m.get("like_count"), "comments": rows}
    (OUT / "comments_smartbuycart7.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("media with comments", len(res))
