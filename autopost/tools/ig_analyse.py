"""Read-only Instagram analysis data for the 4 channels (profile, posts, per-post insights, account insights).

  python autopost/tools/ig_analyse.py [--posts 200] [--insights 150]
Writes autopost/test/ig/<slug>.json. No tokens are written. Only GET requests.
"""
import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import load_config  # noqa: E402
import os  # noqa: E402

GRAPH = "https://graph.facebook.com/v26.0"
OUT = Path("autopost/test/ig")


def get(path: str, token: str, **params) -> dict:
    params["access_token"] = token
    for attempt in range(3):
        r = requests.get(f"{GRAPH}/{path}", params=params, timeout=60)
        try:
            data = r.json()
        except ValueError:
            data = {"raw": r.text[:300]}
        if r.ok:
            return data
        err = data.get("error", {}) if isinstance(data, dict) else {}
        if err.get("code") in (4, 17, 32, 613) and attempt < 2:
            time.sleep(30)
            continue
        return {"_error": {"status": r.status_code, "code": err.get("code"), "message": err.get("message")}}
    return {"_error": "retries"}


REEL_METRICS = ["reach", "views", "likes", "comments", "shares", "saved", "total_interactions", "follows",
                "profile_visits", "ig_reels_avg_watch_time", "ig_reels_video_view_total_time"]
IMG_METRICS = ["reach", "views", "likes", "comments", "shares", "saved", "total_interactions", "follows", "profile_visits"]


def media_insights(mid: str, kind: str, token: str) -> dict:
    metrics = REEL_METRICS if kind in ("VIDEO", "REELS") else IMG_METRICS
    d = get(f"{mid}/insights", token, metric=",".join(metrics))
    if "_error" in d:  # drop metrics this media can't give, one at a time
        out = {}
        for m in metrics:
            x = get(f"{mid}/insights", token, metric=m)
            if "data" in x and x["data"]:
                out[m] = x["data"][0].get("values", [{}])[0].get("value")
        return out
    return {x["name"]: x.get("values", [{}])[0].get("value") for x in d.get("data", [])}


def account(ig: str, token: str) -> dict:
    now = datetime.now(timezone.utc)
    acc = {"windows": []}
    for k in range(3):  # three 30-day windows -> trend
        until = now - timedelta(days=30 * k)
        since = until - timedelta(days=30)
        d = get(f"{ig}/insights", token, metric="reach,views,accounts_engaged,total_interactions,profile_links_taps,"
                "likes,comments,shares,saves,follows_and_unfollows", metric_type="total_value", period="day",
                since=int(since.timestamp()), until=int(until.timestamp()))
        acc["windows"].append({"since": since.date().isoformat(), "until": until.date().isoformat(),
                               "data": {x["name"]: x.get("total_value", {}) for x in d.get("data", [])} if "data" in d else d})
    d = get(f"{ig}/insights", token, metric="reach", period="day",
            since=int((now - timedelta(days=29)).timestamp()), until=int(now.timestamp()))
    acc["reach_daily"] = d.get("data", [{}])[0].get("values") if "data" in d else d
    d = get(f"{ig}/insights", token, metric="follower_count", period="day",
            since=int((now - timedelta(days=29)).timestamp()), until=int(now.timestamp()))
    acc["follower_daily"] = d.get("data", [{}])[0].get("values") if "data" in d else d
    demo = {}
    for bd in ("city", "age", "gender"):
        d = get(f"{ig}/insights", token, metric="follower_demographics", period="lifetime", metric_type="total_value",
                breakdown=bd, timeframe="this_month")
        demo[bd] = d.get("data", [{}])[0].get("total_value") if "data" in d else d
    acc["follower_demographics"] = demo
    return acc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--posts", type=int, default=200)
    ap.add_argument("--insights", type=int, default=150)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    for ch in load_config()["channels"]:
        token, ig = os.environ.get(ch["meta_token_secret"], ""), (ch.get("ig_user_id") or os.environ.get(ch["ig_user_id_secret"], ""))
        if not token or not ig:
            print(ch["slug"], "missing secrets")
            continue
        res = {"slug": ch["slug"], "fetched_at": datetime.now(timezone.utc).isoformat()}
        pid = os.environ.get(ch.get("meta_page_id_secret", ""), "")
        if pid:
            res["page"] = get(pid, token, fields="name,category,category_list,about,fan_count,followers_count,link")
        res["profile"] = get(ig, token, fields="username,name,biography,website,followers_count,follows_count,media_count,"
                             "profile_picture_url")
        media, after = [], None
        while len(media) < a.posts:
            params = {"fields": "id,caption,media_type,media_product_type,timestamp,like_count,comments_count,permalink",
                      "limit": 50}
            if after:
                params["after"] = after
            d = get(f"{ig}/media", token, **params)
            if "data" not in d:
                res["media_error"] = d
                break
            media += d["data"]
            after = d.get("paging", {}).get("cursors", {}).get("after")
            if not d.get("paging", {}).get("next"):
                break
        for i, m in enumerate(media[: a.insights]):
            m["insights"] = media_insights(m["id"], m.get("media_type", ""), token)
        res["media"] = media
        res["stories"] = get(f"{ig}/stories", token, fields="id,timestamp,media_type")
        res["account"] = account(ig, token)
        (OUT / f"{ch['slug']}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(ch["slug"], "posts", len(media), "profile", res["profile"].get("username"))


if __name__ == "__main__":
    main()
