"""Render every new or changed job in autopost/inbox/ (on an autopost/<batch> branch).

For each autopost/inbox/<job_id>/ holding job.json + clip.mp4:
  - skip it if state/jobs/<job_id>.json on main already has this revision rendered
  - render final.mp4 (edit.py), upload clip + final to R2
  - write preview.mp4 next to the clip (committed back to the batch branch, so Claude can show it)
  - write state/jobs/<job_id>.json (status "preview_ready") into the main checkout
Usage (from the workflow): python autopost/process_inbox.py --inbox autopost/inbox --main-root main
"""
import argparse
import json
import shutil
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import now_ist, probe_duration, r2_bucket, r2_client, read_json, write_json  # noqa: E402
from edit import render, revisual  # noqa: E402
import trending  # noqa: E402
from common import channel, load_config  # noqa: E402

META_FIELDS = ("channel", "caption", "yt_title", "yt_description", "hook", "property", "batch", "voice_text", "turns", "disclosure", "post_at", "synthetic_media", "platforms")


def pick_trending(job: dict, state: dict, ch: dict, acfg: dict, taken: set, nobgm: Path, folder: Path):
    """Choose the Instagram trending song now, set its volume from its loudness, and make preview.mp4 with it.
    job.json can steer it: "trending_music_lufs" (baked mode: song level in the pauses, -18 default; -22 softer,
    -15 louder), "trending_volume" / "trending_gap_db" (attach mode),
    "trending_reroll": true (pick a different song), "trending_off": true (Reel posts with our own BGM)."""
    try:
        keep = None if job.get("trending_reroll") else state.get("trending_audio")
        old = (state.get("trending_audio") or {}).get("audio_id")
        excl = (taken | ({old} if old and job.get("trending_reroll") else set())) - ({old} if keep and old else set())
        t = trending.choose(ch, acfg, excl, folder, keep=keep)
        if not t:
            print(f"{job['job_id']}: no usable trending song; Reel will use our BGM", file=sys.stderr)
            return None
        out = {k: t[k] for k in ("audio_id", "title", "artist", "query", "lufs")}
        if acfg.get("mix_mode") == "baked":
            # Bright 2026-12-13 chose "Mix C": WE mix the song in (voice steadied, song rises in pauses and dips
            # under the voice); Instagram attaches the same song at volume 1 (lowest allowed) only for the link.
            music = float(job.get("trending_music_lufs", acfg.get("music_lufs", -18)))
            trending.mix_variant(nobgm, t["file"], t["lufs"], folder / "preview.mp4", polish=True, duck=True,
                                 gap_lufs=music)
            vol = int(acfg.get("attach_volume", 1))
            out.update({"mode": "baked", "music_lufs": music, "volume": vol, "baked_file": "preview.mp4"})
        else:
            gap = float(job.get("trending_gap_db", acfg.get("gap_db", 20)))
            vol = (int(job["trending_volume"]) if job.get("trending_volume")
                   else trending.volume_for(t["lufs"], gap, int(acfg.get("max_volume", 100))))
            trending.mix_preview(nobgm, t["file"], vol, folder / "preview.mp4")
            out.update({"mode": "attach", "volume": vol, "gap_db": gap, "manual_volume": bool(job.get("trending_volume"))})
        t["file"].unlink()
        taken.add(t["audio_id"])
        print(f"{job['job_id']}: trending song {out}")
        return out
    except Exception:
        traceback.print_exc()
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inbox", required=True)
    ap.add_argument("--main-root", required=True, help="path of the main-branch checkout")
    ap.add_argument("--branch", default="")
    a = ap.parse_args()
    inbox = Path(a.inbox)
    jobs_dir = Path(a.main_root) / "autopost" / "state" / "jobs"
    s3, bucket = r2_client(), r2_bucket()
    failures = 0
    music_state = Path(a.main_root) / "autopost" / "state" / "music.json"
    mstate = read_json(music_state, {"next": 0})
    cfg = load_config()
    acfg = cfg.get("trending_audio", {})
    # songs not to reuse: recently posted + already picked for reels still waiting to post
    alog = read_json(Path(a.main_root) / "autopost" / "state" / "audio_log.json", [])
    taken = {x.get("audio_id") for x in alog[-int(acfg.get("no_repeat", 12)):]}
    for sp in jobs_dir.glob("*.json"):
        st = read_json(sp, {})
        if st.get("status") not in {"posted", "failed"} and (st.get("trending_audio") or {}).get("audio_id"):
            taken.add(st["trending_audio"]["audio_id"])
    for job_file in sorted(inbox.glob("*/job.json")):
        folder = job_file.parent
        job = json.loads(job_file.read_text(encoding="utf-8"))
        job_id = job["job_id"]
        revision = int(job.get("revision", 1))
        state_path = jobs_dir / f"{job_id}.json"
        state = read_json(state_path, {})
        if state.get("rendered_revision") == revision and state.get("status") not in {"failed", None}:
            print(f"{job_id}: revision {revision} already rendered, skipping")
            continue
        clip = folder / "clip.mp4"
        final = folder / "final.mp4"
        try:
            if not clip.exists() and job.get("clip_r2_key"):
                # Muse video that came in through Telegram: Muse's own sound is dropped by edit.py
                s3.download_file(bucket, job["clip_r2_key"], str(clip))
                print(f"{job_id}: clip fetched from R2 {job['clip_r2_key']}")
            if not clip.exists():
                raise RuntimeError("clip.mp4 missing")
            if job.get("ready_video"):  # already-edited video (e.g. Ungal Veetu Pillai tours): post as-is
                shutil.copyfile(clip, final)
                job.setdefault("music_index", None)
                info = {"ready_video": True, "seconds": round(probe_duration(clip), 2)}
                if (folder / "nobgm.mp4").exists():  # voice-only copy: the Instagram Reel gets a trending song on it
                    info["nobgm_file"] = "nobgm.mp4"
            # BGMs take turns: each new video gets the next track; a re-render keeps its track
            elif "music_index" in state:
                job["music_index"] = state["music_index"]
            elif "music_index" not in job:
                job["music_index"] = mstate["next"]
                mstate["next"] += 1
                write_json(music_state, mstate)
            if not job.get("ready_video") and job.get("reuse_audio_revision") and state.get("render"):
                # picture-only fix: keep the earlier revision's audio, so the voice is not generated again
                ar = int(job["reuse_audio_revision"])
                old_final = folder / "old_final.mp4"
                s3.download_file(bucket, f"autopost/{job_id}/final-r{ar}.mp4", str(old_final))
                old_nb = folder / "old_nobgm.mp4"
                try:
                    s3.download_file(bucket, f"autopost/{job_id}/final-r{ar}-nobgm.mp4", str(old_nb))
                except Exception:
                    old_nb = None
                info = revisual(job, clip, final, old_final, old_nb, state["render"])
                old_final.unlink(missing_ok=True)
                if old_nb:
                    old_nb.unlink(missing_ok=True)
            elif not job.get("ready_video"):
                info = render(job, clip, final)
            raw_key = f"autopost/{job_id}/clip.mp4"
            final_key = f"autopost/{job_id}/final-r{revision}.mp4"
            s3.upload_file(str(clip), bucket, raw_key, ExtraArgs={"ContentType": "video/mp4"})
            s3.upload_file(str(final), bucket, final_key, ExtraArgs={"ContentType": "video/mp4"})
            story_key = None
            if (folder / "story.mp4").exists():  # optional short cut for Instagram Stories (max 60 s)
                story_key = f"autopost/{job_id}/story-r{revision}.mp4"
                s3.upload_file(str(folder / "story.mp4"), bucket, story_key, ExtraArgs={"ContentType": "video/mp4"})
            ig_key = None
            if info.get("nobgm_file"):
                nb = final.with_name(info["nobgm_file"])
                ig_key = f"autopost/{job_id}/final-r{revision}-nobgm.mp4"
                s3.upload_file(str(nb), bucket, ig_key, ExtraArgs={"ContentType": "video/mp4"})
            trend = None
            if ig_key and acfg.get("enabled") and acfg.get("pick_at_render", True) and not job.get("trending_off"):
                trend = pick_trending(job, state, channel(cfg, job["channel"]), acfg, taken, nb, folder)
                if trend and trend.get("mode") == "baked":  # the Reel uploads our own mix (song inside)
                    s3.upload_file(str(folder / "preview.mp4"), bucket, ig_key, ExtraArgs={"ContentType": "video/mp4"})
                    trend.pop("baked_file", None)
            if info.get("nobgm_file"):
                nb.unlink()
            if not trend:
                shutil.copyfile(final, folder / "preview.mp4")
            final.unlink()
            state.update({k: job.get(k) for k in META_FIELDS if k in job})
            state["music_index"] = job["music_index"]
            state.update({
                "job_id": job_id,
                "status": "preview_ready",
                "rendered_revision": revision,
                "rendered_at": now_ist().isoformat(timespec="seconds"),
                "branch": a.branch,
                "r2_clip": raw_key,
                "r2_final": final_key,
                "r2_final_nobgm": ig_key,
                "r2_story": story_key,
                "render": info,
                "trending_audio": trend,
                "error": None,
            })
            state.setdefault("created_at", state["rendered_at"])
            print(f"{job_id}: rendered {info}")
        except Exception as exc:  # keep going with the other jobs
            failures += 1
            traceback.print_exc()
            state.update({"job_id": job_id, "channel": job.get("channel"), "status": "failed",
                          "rendered_revision": revision, "error": str(exc)[:1500],
                          "rendered_at": now_ist().isoformat(timespec="seconds"), "branch": a.branch})
        write_json(state_path, state)
    if failures:
        print(f"{failures} job(s) failed; see state files", file=sys.stderr)


if __name__ == "__main__":
    main()
