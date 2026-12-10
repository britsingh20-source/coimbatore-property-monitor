"""Read-only: when do Coimbatore property channels (config/channels.json competitors) post, and which posting
hours get the most views? YouTube uploads via Data API; Instagram accounts found in their YouTube channel text
are read via business_discovery (likes/comments). Writes autopost/test/niche_timing.json. Only GET requests."""
import json, os, re, sys
from datetime import datetime, timezone
import requests

YT = "https://www.googleapis.com/youtube/v3"
KEY = os.environ["YOUTUBE_API_KEY"]
GRAPH = "https://graph.facebook.com/v26.0"


def yt(path, **p):
    p["key"] = KEY
    r = requests.get(f"{YT}/{path}", params=p, timeout=60)
    r.raise_for_status()
    return r.json()


def dur_s(iso):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    return sum(int(x or 0) * k for x, k in zip(m.groups(), (3600, 60, 1))) if m else 0


out = {"fetched_at": datetime.now(timezone.utc).isoformat(), "youtube": [], "instagram": [], "errors": []}
comps = json.load(open("config/channels.json"))
comps = comps.get("channels", comps) if isinstance(comps, dict) else comps
ig_names = set()
for c in comps:
    try:
        ch = yt("channels", part="snippet,contentDetails,statistics,brandingSettings", forHandle=c["handle"])["items"][0]
        text = (ch["snippet"].get("description") or "") + " " + json.dumps(ch.get("brandingSettings", {}))
        ig_names.update(u for u in re.findall(r"instagram\.com/([A-Za-z0-9_.]{3,30})", text) if u not in {"p", "reel", "explore"})
        up = ch["contentDetails"]["relatedPlaylists"]["uploads"]
        ids, tok = [], None
        while len(ids) < 300:
            r = yt("playlistItems", part="contentDetails", playlistId=up, maxResults=50, **({"pageToken": tok} if tok else {}))
            ids += [i["contentDetails"]["videoId"] for i in r["items"]]
            tok = r.get("nextPageToken")
            if not tok:
                break
        for i in range(0, len(ids), 50):
            for v in yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]))["items"]:
                out["youtube"].append({"channel": c["name"], "subs": int(ch["statistics"].get("subscriberCount", 0)),
                                       "published": v["snippet"]["publishedAt"], "views": int(v["statistics"].get("viewCount", 0)),
                                       "likes": int(v["statistics"].get("likeCount", 0)), "seconds": dur_s(v["contentDetails"]["duration"])})
    except Exception as e:
        out["errors"].append(f"yt {c.get('handle')}: {e}"[:300])
tok, me = os.environ.get("UVP_META_TOKEN"), "17841467328277899"
extra = [x for x in os.environ.get("EXTRA_IG", "").split(",") if x]
for u in sorted(ig_names | set(extra)):
    try:
        f = f"business_discovery.username({u}){{username,followers_count,media.limit(150){{timestamp,like_count,comments_count,media_product_type}}}}"
        r = requests.get(f"{GRAPH}/{me}", params={"fields": f, "access_token": tok}, timeout=60).json()
        bd = r.get("business_discovery")
        if not bd:
            out["errors"].append(f"ig {u}: {str(r)[:200]}"); continue
        for m in bd.get("media", {}).get("data", []):
            out["instagram"].append({"account": u, "followers": bd.get("followers_count"), **m})
    except Exception as e:
        out["errors"].append(f"ig {u}: {e}"[:300])
out["ig_accounts_found"] = sorted(ig_names)
os.makedirs("autopost/test", exist_ok=True)
json.dump(out, open("autopost/test/niche_timing.json", "w"), indent=1)
print(len(out["youtube"]), "yt videos;", len(out["instagram"]), "ig posts;", out["ig_accounts_found"], out["errors"][:10])
