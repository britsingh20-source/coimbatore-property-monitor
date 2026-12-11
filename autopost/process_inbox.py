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
from edit import render  # noqa: E402

META_FIELDS = ("channel", "caption", "yt_title", "yt_description", "hook", "property", "batch", "voice_text", "turns", "disclosure", "post_at", "synthetic_media")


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
            if not job.get("ready_video"):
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
                nb.unlink()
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
