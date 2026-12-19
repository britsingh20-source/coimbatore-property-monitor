"""Comment-to-DM auto reply for the 4 property channels (brings back the old n8n "Comment AREA" loop).

Every run (GitHub cron, ~10 min):
  - reads the latest reels of each channel,
  - finds new comments asking for AREA / PRICE / DETAILS / LOCATION,
  - sends the property details by Instagram private reply (DM) when a token with
    instagram_manage_messages is available (secret IG_DM_TOKEN, or the channel token),
  - replies under the comment (says "sent to DM", or gives area + price + number if the DM can't go).
State: autopost/state/comment_replies.json (one entry per handled comment, so nobody gets two replies).

  python autopost/comment_reply.py [--dry-run] [--channel slug]
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import JOBS_DIR, STATE_DIR, load_config, read_json, write_json  # noqa: E402

GRAPH = "https://graph.facebook.com/v26.0"
STATE = STATE_DIR / "comment_replies.json"
MAX_AGE = timedelta(days=3)       # don't answer old backlog
MAX_PER_CHANNEL = 25              # per run
ASK = re.compile(r"\b(area|aera|arae|areya|ariya|atea|price|rate|details?|detail|location|loc|available|availability|"
                 r"interested|address|cents?|sq\.?ft|pp|info|dm|arrea|aerea|evlo|evvalavu|enga|how much)\b|ஏரியா|விலை|இடம்|விவரம்|எங்கே", re.I)


def g(method: str, path: str, token: str, **kw) -> dict:
    kw.setdefault("timeout", 45)
    if method == "GET":
        kw.setdefault("params", {})["access_token"] = token
        r = requests.get(f"{GRAPH}/{path}", **kw)
    else:
        kw.setdefault("params", {})["access_token"] = token
        r = requests.post(f"{GRAPH}/{path}", **kw)
    try:
        d = r.json()
    except ValueError:
        d = {"error": {"message": r.text[:200]}}
    if not r.ok and "error" not in d:
        d["error"] = {"message": f"HTTP {r.status_code}"}
    return d


def job_index() -> dict:
    """media_id -> job (property details we already know)."""
    out = {}
    for f in JOBS_DIR.glob("*.json"):
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        mid = ((j.get("post_results") or {}).get("instagram") or {}).get("media_id")
        if mid:
            out[str(mid)] = j
    return out


def details_from_caption(caption: str) -> dict:
    lines = [x.strip() for x in (caption or "").splitlines() if x.strip()]
    d = {"title": lines[0] if lines else "", "facts": []}
    for x in lines[1:]:
        if x[:1] in "📍🏠🏡📐🏗🧭🚗✅🏦💰🛣☀" or x.startswith(("📍", "🏗️", "🛣️", "☀️")):
            d["facts"].append(x)
        if x.startswith("📍"):
            d["area"] = re.sub(r"^📍\s*(Location:\s*)?", "", x)
        if "💰" in x:
            d["price"] = re.sub(r"^💰\s*(Price:\s*)?", "", x)
    return d


def property_info(media: dict, job: dict | None) -> dict:
    info = details_from_caption(media.get("caption", ""))
    if job:
        p = job.get("property") or {}
        info["area"] = p.get("location") or info.get("area")
        if p.get("price"):
            info["price"] = "₹" + p["price"].lstrip("₹").strip()
    info.setdefault("area", "Coimbatore")
    return info


def dm_text(info: dict, phone: str, name: str) -> str:
    facts = "\n".join(info["facts"][:9]) or f"📍 {info['area']}"
    return (f"Vanakkam 🙏 {name} reel-la neenga kettha property details:\n\n{info['title']}\n\n{facts}\n\n"
            f"📞 Site visit / full details: {phone}\n"
            f"Call or WhatsApp pannunga. Daily new Coimbatore veedu-ku page-a follow pannunga 🏡")


PUBLIC_DM = [
    "Details DM-la anuppiyirukom 👍 Requests-la irundha Accept pannunga 🙏",
    "Full details unga DM-ku vandhurukkum ✅ Message requests-um check pannunga.",
    "DM check pannunga, details anuppiyachu 📩 Site visit-ku {phone}",
    "Details sent to your DM 👍 If it is in Requests, please tap Accept.",
]
PUBLIC_NO_DM = [
    "📍 {area} • {price} • Full details & site visit: {phone} 🙏",
    "Area: {area} 📍 Price: {price} 💰 Call / WhatsApp {phone}",
    "{area} 🏡 {price}. Site visit-ku {phone} ku call pannunga 👍",
]


def page_token(page_id: str, token: str, cache: dict) -> str:
    if not page_id:
        return ""
    if page_id not in cache:
        d = g("GET", page_id, token, params={"fields": "access_token"})
        cache[page_id] = d.get("access_token", "")
    return cache[page_id]


def send_dm(ig: str, page_id: str, tokens: list, comment_id: str, text: str, cache: dict) -> tuple[bool, str]:
    body = {"recipient": {"comment_id": comment_id}, "message": {"text": text}}
    last = ""
    for tok in tokens:
        for target, t in ((page_id, page_token(page_id, tok, cache)), (ig, tok)):
            if not target or not t:
                continue
            d = g("POST", f"{target}/messages", t, json=body)
            if "error" not in d:
                return True, ""
            last = d["error"].get("message", "")[:160]
    return False, last


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--channel")
    a = ap.parse_args()
    cfg = load_config()
    state = read_json(STATE, {})
    jobs = job_index()
    now = datetime.now(timezone.utc)
    dm_token = os.environ.get("IG_DM_TOKEN", "").strip()
    cache: dict = {}
    report = []
    for ch in cfg["channels"]:
        slug = ch["slug"]
        if a.channel and slug != a.channel:
            continue
        if not ch.get("ig_user_id_secret") or not ch.get("meta_token_secret"):
            continue
        tok = os.environ.get(ch["meta_token_secret"], "").strip()
        ig = ch.get("ig_user_id") or os.environ.get(ch["ig_user_id_secret"], "").strip()
        page_id = os.environ.get(ch.get("meta_page_id_secret", ""), "").strip()
        phone = ch.get("phone") or ch.get("phone_number") or ""
        if not tok or not ig:
            report.append(f"{slug}: missing secrets")
            continue
        tokens = [t for t in (dm_token, tok) if t]
        me = g("GET", ig, tok, params={"fields": "username"}).get("username", "")
        media = g("GET", f"{ig}/media", tok, params={"fields": "id,caption,timestamp", "limit": 20}).get("data", [])
        done = 0
        for m in media:
            if done >= MAX_PER_CHANNEL:
                break
            cs = g("GET", f"{m['id']}/comments", tokens[0], params={
                "fields": "id,text,username,timestamp,replies{username}", "limit": 50})
            if "error" in cs:
                cs = g("GET", f"{m['id']}/comments", tok, params={
                    "fields": "id,text,username,timestamp,replies{username}", "limit": 50})
            if "error" in cs:
                report.append(f"{slug}: can't read comments ({cs['error'].get('message', '')[:90]})")
                break
            info = None
            for c in cs.get("data", []):
                cid = c["id"]
                if cid in state or (me and c.get("username") == me):
                    continue
                ts = datetime.fromisoformat(c["timestamp"].replace("+0000", "+00:00"))
                if now - ts > MAX_AGE or not ASK.search(c.get("text") or ""):
                    continue
                if any(r.get("username") == me for r in (c.get("replies") or {}).get("data", [])):
                    state[cid] = {"skipped": "already replied", "at": now.isoformat()}
                    continue
                info = info or property_info(m, jobs.get(m["id"]))
                n = len(state)
                if a.dry_run:
                    report.append(f"{slug}: would answer '{(c.get('text') or '')[:30]}' on {m['id']} -> {info['area']}")
                    done += 1
                    continue
                ok, why = send_dm(ig, page_id, tokens, cid, dm_text(info, phone, ch["name"]), cache)
                tmpl = (PUBLIC_DM if ok else PUBLIC_NO_DM)
                msg = tmpl[n % len(tmpl)].format(area=info["area"], price=info.get("price", "price DM-la"), phone=phone)
                pr = g("POST", f"{cid}/replies", tokens[0], data={"message": msg})
                if "error" in pr and tokens[0] != tok:
                    pr = g("POST", f"{cid}/replies", tok, data={"message": msg})
                state[cid] = {"channel": slug, "media": m["id"], "dm": ok, "dm_error": why or None,
                              "public": "error" not in pr, "public_error": pr.get("error", {}).get("message", "")[:160] or None,
                              "at": now.isoformat()}
                done += 1
                report.append(f"{slug}: comment {cid} dm={ok} public={'error' not in pr}")
        report.append(f"{slug}: handled {done}")
    if not a.dry_run:
        write_json(STATE, state)
    print("\n".join(report))


if __name__ == "__main__":
    main()
