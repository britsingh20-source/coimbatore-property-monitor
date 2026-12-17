"""Post the next approved reel when a time slot is due.

Runs every 30 minutes from GitHub Actions. If a slot in config "slots" (IST) has passed within
late_window_minutes and has not been used today, the oldest approved job is posted to its channel
(Instagram Reel, Facebook Reel, YouTube Short). Results go into state/jobs/<job_id>.json and
state/slots.json. Use --force to post one job now regardless of the clock.
"""
import argparse
import json
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import IST, JOBS_DIR, STATE_DIR, channel, env, load_config, now_ist, r2_bucket, r2_client, read_json, write_json  # noqa: E402

GRAPH = "https://graph.facebook.com/v26.0"
SLOTS_PATH = STATE_DIR / "slots.json"


def meta(resp: requests.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text[:800]}
    if not resp.ok:
        raise RuntimeError(f"Meta HTTP {resp.status_code}: {json.dumps(data, ensure_ascii=False)[:1200]}")
    return data


AUDIO_LOG = JOBS_DIR.parent / "audio_log.json"


def pick_trending_audio(ch: dict, acfg: dict) -> dict | None:
    """A trending/popular licensed song from Instagram's Audio API, avoiding recent repeats."""
    token, ig = env(ch["meta_token_secret"]), (ch.get("ig_user_id") or env(ch["ig_user_id_secret"]))
    used = read_json(AUDIO_LOG, [])
    recent = {u.get("audio_id") for u in used[-int(acfg.get("no_repeat", 12)):]}
    max_s = float(acfg.get("max_seconds", 400))
    for q in acfg.get("queries", ["tamil"]):
        params = {"audio_type": "music", "user_id": ig, "access_token": token}
        if q:
            params["search_query"] = q
        try:
            d = meta(requests.get(f"{GRAPH}/ig_audio", params=params, timeout=30))
        except Exception as exc:
            print("audio search failed:", exc, file=sys.stderr)
            continue
        for a in d.get("audio", [])[: int(acfg.get("top_n", 10))]:
            if a.get("audio_id") and a["audio_id"] not in recent and a.get("duration_in_ms", 0) / 1000 <= max_s:
                return {"audio_id": a["audio_id"], "title": a.get("title"), "artist": a.get("display_artist"), "query": q}
    return None


def post_instagram(ch: dict, url: str, caption: str, story: bool = False, audio: dict | None = None,
                   audio_volume: int = 12) -> dict:
    token, ig = env(ch["meta_token_secret"]), (ch.get("ig_user_id") or env(ch["ig_user_id_secret"]))
    data = ({"media_type": "STORIES", "video_url": url, "access_token": token} if story else
            {"media_type": "REELS", "video_url": url, "caption": caption, "share_to_feed": "true", "access_token": token})
    if audio and not story:
        data["audio_configuration"] = json.dumps({"audio_id": audio["audio_id"], "audio_volume": int(audio_volume),
                                                  "video_volume": 100, "should_loop_audio": True})
    c = meta(requests.post(f"{GRAPH}/{ig}/media", data=data, timeout=60))
    cid = c["id"]
    for _ in range(40):
        st = meta(requests.get(f"{GRAPH}/{cid}", params={"fields": "status_code,status", "access_token": token}, timeout=30))
        code = str(st.get("status_code", "")).upper()
        if code == "FINISHED":
            break
        if code in {"ERROR", "EXPIRED"}:
            raise RuntimeError(f"Instagram processing failed: {st}")
        time.sleep(8)
    else:
        raise RuntimeError("Instagram container did not finish in time")
    pub = meta(requests.post(f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60))
    mid = pub["id"]
    if story:
        return {"media_id": mid}
    link = meta(requests.get(f"{GRAPH}/{mid}", params={"fields": "permalink", "access_token": token}, timeout=30))
    return {"media_id": mid, "url": link.get("permalink")}


def post_facebook(ch: dict, video: Path, caption: str) -> dict:
    token, page = env(ch["meta_token_secret"]), env(ch["meta_page_id_secret"])
    start = meta(requests.post(f"{GRAPH}/{page}/video_reels", data={"upload_phase": "start", "access_token": token}, timeout=60))
    with video.open("rb") as fh:
        meta(requests.post(start["upload_url"], headers={"Authorization": f"OAuth {token}", "offset": "0",
                                                         "file_size": str(video.stat().st_size)}, data=fh, timeout=600))
    done = meta(requests.post(f"{GRAPH}/{page}/video_reels", data={"upload_phase": "finish", "video_id": start["video_id"],
                                                                    "video_state": "PUBLISHED", "description": caption,
                                                                    "access_token": token}, timeout=60))
    if done.get("success") is not True:
        raise RuntimeError(f"Facebook Reel not confirmed: {done}")
    return {"video_id": start["video_id"], "url": f"https://www.facebook.com/reel/{start['video_id']}"}


def post_youtube(ch: dict, video: Path, title: str, description: str, synthetic: bool = True) -> dict:
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(token=None, refresh_token=env(ch["yt_refresh_token_secret"]),
                        token_uri="https://oauth2.googleapis.com/token",
                        client_id=env(ch.get("yt_client_id_secret", "YOUTUBE_CLIENT_ID")),
                        client_secret=env(ch.get("yt_client_secret_secret", "YOUTUBE_CLIENT_SECRET")))
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    title = title.strip()
    if "#shorts" not in title.lower() and len(title) <= 91:
        title += " #Shorts"
    req = yt.videos().insert(
        part="snippet,status",
        body={"snippet": {"title": title[:100], "description": description[:4900], "categoryId": "22",
                          "tags": ["Coimbatore Real Estate", "Coimbatore Property", "House For Sale", "Shorts"]},
              "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": synthetic}},
        media_body=MediaFileUpload(str(video), mimetype="video/mp4", resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return {"video_id": resp["id"], "url": f"https://youtube.com/shorts/{resp['id']}"}


def due_slot(cfg: dict, slots_state: dict, now: datetime) -> str | None:
    today = now.strftime("%Y-%m-%d")
    used = set(slots_state.get(today, {}))
    window = timedelta(minutes=int(cfg.get("late_window_minutes", 150)))
    due = None
    for hhmm in cfg["slots"]:
        h, m = map(int, hhmm.split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if at <= now < at + window and hhmm not in used:
            due = hhmm  # latest passed slot wins; earlier missed ones are dropped
    return due


def next_job(today: str = "") -> tuple[Path, dict] | None:
    """Oldest approved job, skipping channels that already posted today (one reel per channel per day)."""
    approved, posted_today = [], set()
    for p in sorted(JOBS_DIR.glob("*.json")):
        s = read_json(p, {})
        if today and (s.get("posted_at") or "").startswith(today):
            posted_today.add(s.get("channel"))
    for p in sorted(JOBS_DIR.glob("*.json")):
        s = read_json(p, {})
        if (s.get("status") == "approved" and s.get("channel") not in posted_today and not s.get("post_at")
                and s.get("channel") not in OWN_SLOT_CHANNELS):
            approved.append((s.get("approved_at") or "", s.get("job_id"), p, s))
    if not approved:
        return None
    approved.sort()
    return approved[0][2], approved[0][3]


def publish(cfg: dict, job: dict, only: list | None = None) -> dict:
    ch = channel(cfg, job["channel"])
    s3, bucket = r2_client(), r2_bucket()
    caption = job["caption"].strip()
    disclosure = job.get("disclosure", cfg.get("disclosure", ""))  # a job can carry its own (e.g. real footage + AI voice)
    if disclosure and disclosure not in caption:
        caption += "\n\n" + disclosure
    results, errors = {}, {}
    with tempfile.TemporaryDirectory() as td:
        video = Path(td) / "final.mp4"
        s3.download_file(bucket, job["r2_final"], str(video))
        url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": job["r2_final"]}, ExpiresIn=6 * 3600)
        story_url = (s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": job["r2_story"]}, ExpiresIn=6 * 3600)
                     if job.get("r2_story") else url)  # Stories take max 60 s: long videos carry a short story cut
        acfg = cfg.get("trending_audio", {})

        def ig_reel():
            if acfg.get("enabled") and job.get("r2_final_nobgm") and not job.get("trending_off"):
                chosen = job.get("trending_audio")  # picked at render time; Bright heard it in the preview
                vol = int(chosen["volume"]) if chosen else acfg.get("volume", 6)
                audio = {k: chosen.get(k) for k in ("audio_id", "title", "artist", "query")} if chosen else None
                if not audio:  # rendered before 2026-12-13: pick now, instrumental only, level measured
                    try:
                        import shutil
                        import subprocess
                        import trending
                        if not shutil.which("ffmpeg"):  # only needed for the measurement; not on the runner by default
                            subprocess.run("sudo apt-get -qq update && sudo apt-get -qq install -y ffmpeg", shell=True,
                                           check=True, capture_output=True, timeout=300)
                        used = {u.get("audio_id") for u in read_json(AUDIO_LOG, [])[-int(acfg.get("no_repeat", 12)):]}
                        t = trending.choose(ch, acfg, used, Path(td))
                        if t and acfg.get("mix_mode") == "baked":  # mix the song in now, attach it at volume 1
                            nb = Path(td) / "nobgm.mp4"
                            s3.download_file(bucket, job["r2_final_nobgm"], str(nb))
                            trending.mix_variant(nb, t["file"], t["lufs"], Path(td) / "baked.mp4", polish=True,
                                                 duck=True, gap_lufs=float(acfg.get("music_lufs", -18)))
                            baked_key = job["r2_final_nobgm"].replace("-nobgm.mp4", "-baked.mp4")
                            s3.upload_file(str(Path(td) / "baked.mp4"), bucket, baked_key,
                                           ExtraArgs={"ContentType": "video/mp4"})
                            job["r2_final_nobgm"] = baked_key
                            vol = int(acfg.get("attach_volume", 1))
                            audio = {k: t[k] for k in ("audio_id", "title", "artist", "query")}
                        elif t:
                            vol = trending.volume_for(t["lufs"], float(acfg.get("gap_db", 20)), int(acfg.get("max_volume", 100)))
                            audio = {k: t[k] for k in ("audio_id", "title", "artist", "query")}
                    except Exception as exc:
                        print("measured trending pick failed:", exc, file=sys.stderr)
                if not audio:
                    audio = pick_trending_audio(ch, acfg)
                if audio:
                    nb_url = s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": job["r2_final_nobgm"]},
                                                       ExpiresIn=6 * 3600)
                    try:
                        r = post_instagram(ch, nb_url, caption, audio=audio, audio_volume=vol)
                        r["audio"] = audio
                        log = read_json(AUDIO_LOG, [])
                        log.append({**audio, "volume": vol, "job_id": job["job_id"], "channel": ch["slug"]})
                        write_json(AUDIO_LOG, log[-200:])
                        return r
                    except Exception as exc:  # fall back to the version with our own BGM
                        print("reel with trending audio failed, posting with own BGM:", exc, file=sys.stderr)
            return post_instagram(ch, url, caption)

        steps = {
            "instagram": ig_reel,
            "instagram_story": lambda: post_instagram(ch, story_url, caption, story=True),
            "facebook": lambda: post_facebook(ch, video, caption),
            "youtube": lambda: post_youtube(ch, video, job.get("yt_title") or job["caption"][:90],
                                            (job.get("yt_description") or caption) + ("\n\n" + disclosure if disclosure else ""),
                                            synthetic=job.get("synthetic_media", True)),
        }
        # a job may limit itself to some of the channel's platforms, e.g. {"platforms": ["youtube"]}
        for name in (only if only is not None else (job.get("platforms") or ch.get("platforms", []))):
            try:
                results[name] = steps[name]()
                print(f"{job['job_id']} -> {ch['slug']} {name}: {results[name]}")
            except Exception as exc:
                errors[name] = str(exc)[:1500]
                print(f"{job['job_id']} -> {ch['slug']} {name} FAILED: {exc}", file=sys.stderr)
    if results and not errors and only is None:
        for key in (job.get("r2_clip"), job.get("r2_final"), job.get("r2_final_nobgm"), job.get("r2_story")):
            if key:
                try:
                    s3.delete_object(Bucket=bucket, Key=key)
                except Exception:
                    pass
    return {"results": results, "errors": errors}


def catch_up_stories(cfg: dict) -> None:
    """Retry the Instagram reel/story for jobs posted in the last 24 h where they are missing (e.g. expired token)."""
    import datetime as dt
    for p in sorted(JOBS_DIR.glob("*.json")):
        s = read_json(p, {})
        res = s.get("post_results") or {}
        ch = next((c for c in cfg["channels"] if c["slug"] == s.get("channel")), None)
        wanted = s.get("platforms") or (ch or {}).get("platforms", [])
        missing = [x for x in ("instagram", "instagram_story") if x in wanted and x not in res]
        if not ch or not missing or not res or not s.get("r2_final") or s.get("story_tries", 0) >= 3:
            continue
        try:
            if dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(s["posted_at"]) > dt.timedelta(hours=24):
                continue
        except Exception:
            continue
        s["story_tries"] = s.get("story_tries", 0) + 1
        out = publish(cfg, s, only=missing)
        res.update(out["results"])
        s["post_results"] = res
        errs = s.get("post_errors") or {}
        for x in missing:
            errs.pop(x, None)
        errs.update(out["errors"])
        s["post_errors"] = errs
        if not errs:
            s["status"] = "posted"
        write_json(p, s)


OWN_SLOT_CHANNELS: set = set()


def post_own_slots(cfg: dict, slots_state: dict, now: datetime) -> None:
    """Channels with their own "slots" list (e.g. Ungal Veetu Pillai) post their oldest approved job in each of
    their own peak slots: several reels a day, independent of the 4-channel rotation."""
    today = now.strftime("%Y-%m-%d")
    window = timedelta(minutes=int(cfg.get("late_window_minutes", 150)))
    for ch in cfg["channels"]:
        if not ch.get("slots"):
            continue
        used = slots_state.setdefault(today, {})
        due = None
        for hhmm in ch["slots"]:
            h, m = map(int, hhmm.split(":"))
            at = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if at <= now < at + window and f"{ch['slug']} {hhmm}" not in used:
                due = hhmm
        if not due:
            continue
        key = f"{ch['slug']} {due}"
        jobs = []
        for p in sorted(JOBS_DIR.glob("*.json")):
            s = read_json(p, {})
            if s.get("status") == "approved" and s.get("channel") == ch["slug"] and not s.get("post_at"):
                jobs.append((s.get("approved_at") or "", s.get("job_id"), p, s))
        if not jobs:
            used[key] = "empty-queue"
            continue
        jobs.sort()
        _, _, path, job = jobs[0]
        job["status"] = "posting"
        write_json(path, job)
        out = publish(cfg, job)
        job["posted_at"] = now_ist().isoformat(timespec="seconds")
        job["slot"] = f"{today} {due}"
        job["post_results"] = out["results"]
        job["post_errors"] = out["errors"]
        job["status"] = "posted" if out["results"] and not out["errors"] else ("partial" if out["results"] else "post_failed")
        write_json(path, job)
        used[key] = job["job_id"]


def post_timed(now: datetime) -> None:
    """Approved jobs with a fixed "post_at" time (IST, e.g. 2026-12-11T07:00:00+05:30) post once that time has
    passed, outside the slot rotation. A job more than 6 hours late is left alone so it never posts at a strange hour."""
    cfg = load_config()
    for p in sorted(JOBS_DIR.glob("*.json")):
        job = read_json(p, {})
        if job.get("status") != "approved" or not job.get("post_at"):
            continue
        at = datetime.fromisoformat(job["post_at"])
        if now < at or now - at > timedelta(hours=6):
            continue
        job["status"] = "posting"
        write_json(p, job)
        out = publish(cfg, job)
        job["posted_at"] = now_ist().isoformat(timespec="seconds")
        job["slot"] = "timed " + job["post_at"]
        job["post_results"] = out["results"]
        job["post_errors"] = out["errors"]
        job["status"] = "posted" if out["results"] and not out["errors"] else ("partial" if out["results"] else "post_failed")
        write_json(p, job)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="post the next approved job now")
    a = ap.parse_args()
    cfg = load_config()
    now = now_ist()
    try:
        catch_up_stories(cfg)
    except Exception as exc:
        print("story catch-up failed:", exc, file=sys.stderr)
    try:
        post_timed(now)
    except Exception as exc:
        print("timed post failed:", exc, file=sys.stderr)
    slots_state = read_json(SLOTS_PATH, {})
    OWN_SLOT_CHANNELS.update(c["slug"] for c in cfg["channels"] if c.get("slots"))
    try:
        post_own_slots(cfg, slots_state, now)
    except Exception as exc:
        print("own-slot post failed:", exc, file=sys.stderr)
    slot = "manual-" + now.strftime("%H%M") if a.force else due_slot(cfg, slots_state, now)
    if not slot:
        print(f"{now:%Y-%m-%d %H:%M} IST: no slot due")
        write_json(SLOTS_PATH, slots_state)
        return
    today = now.strftime("%Y-%m-%d")
    picked = next_job("" if a.force else today)
    if not picked:
        slots_state.setdefault(today, {})[slot] = "empty-queue"
        print(f"Slot {slot}: no approved video for a channel that hasn't posted today")
    else:
        path, job = picked
        job["status"] = "posting"
        write_json(path, job)
        out = publish(cfg, job)
        job["posted_at"] = now_ist().isoformat(timespec="seconds")
        job["slot"] = f"{today} {slot}"
        job["post_results"] = out["results"]
        job["post_errors"] = out["errors"]
        job["status"] = "posted" if out["results"] and not out["errors"] else ("partial" if out["results"] else "post_failed")
        write_json(path, job)
        slots_state.setdefault(today, {})[slot] = job["job_id"]
    # keep two weeks of slot history
    cutoff = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    slots_state = {d: v for d, v in slots_state.items() if d >= cutoff}
    write_json(SLOTS_PATH, slots_state)


if __name__ == "__main__":
    main()
