import os

from area_search import search_areas
from location_matcher import match_location
from metadata_prefilter import build_analysis_queue
from property_analyzer import RetryableAnalysisError
from analysis_recovery import analyze_with_recovery, notify_blocked
from records import legacy_retry_videos, upsert_record
from state_store import (
    eligible,
    load_state,
    mark_failure,
    mark_success,
    register_videos,
    save_state,
)
from video_pipeline import build_video_job
from youtube_monitor import main as monitor_channels


MAX_PER_RUN = int(os.environ.get("MAX_VIDEOS_PER_RUN", "3"))


def _authoritative_location_values(video: dict, result: dict) -> tuple[str, ...]:
    """Prefer Gemini's extracted property locality over channel/marketing keywords."""
    extracted = str(result.get("location") or "").strip()
    if extracted.casefold() not in {
        "",
        "unknown",
        "not specified",
        "not available",
        "coimbatore",
        "coimbatore, tamil nadu",
    }:
        return (extracted,)
    return (
        str(video.get("title") or ""),
        str(video.get("description") or ""),
    )


def run() -> None:
    state = load_state()
    recent = monitor_channels()
    recent_ids = {video["video_id"] for video in recent}
    # Per-area search (Karamadai / Vadavalli / Saravanampatti / Idigarai zones).
    area_videos = [v for v in search_areas() if v["video_id"] not in recent_ids]
    recent += area_videos
    recent_ids |= {video["video_id"] for video in area_videos}
    videos = recent + [
        video for video in legacy_retry_videos()
        if video["video_id"] not in recent_ids
    ]
    register_videos(state, videos)

    eligible_videos = [video for video in videos if eligible(state, video)]
    queue = build_analysis_queue(eligible_videos, recent_ids, MAX_PER_RUN)
    print(
        f"Recent: {len(recent)} | Including legacy retries: {len(videos)} "
        f"| Eligible before metadata filter: {len(eligible_videos)} | Gemini queue: {len(queue)}"
    )

    hard_failures = 0
    retryable_failures = 0
    recovery_detail = ""
    for video in queue:
        video_id = video["video_id"]
        try:
            result = analyze_with_recovery(video, state)
            location = match_location(*_authoritative_location_values(video, result))
            upsert_record(video, result, location)
            if result.get("is_property_listing") and location["is_target_location"]:
                build_video_job(video, result, location)
            mark_success(state, video_id, bool(location["is_target_location"]))
            print(f"Processed {video_id}: target={location['is_target_location']}")
        except RetryableAnalysisError as error:
            recovery_detail = str(error)
            retryable_failures += 1
            mark_failure(state, video_id, error, always_retry=True)
            if getattr(error, "retry_at", None):
                state["videos"][video_id]["next_retry_at"] = error.retry_at
            print(f"RETRY {video_id}: {error}")
            save_state(state)
            print("Stopping further Gemini calls for this run after a transient API/quota error.")
            break
        except Exception as error:
            hard_failures += 1
            mark_failure(state, video_id, error)
            print(f"ERROR {video_id}: {error}")
        finally:
            save_state(state)

    if retryable_failures:
        print(f"Deferred {retryable_failures} video(s); state backoff will retry them automatically.")
    if retryable_failures or hard_failures:
        message = "Property analysis did not complete."
        if retryable_failures:
            message = recovery_detail
        else:
            message = f"{hard_failures} video(s) had non-retryable analysis failures."
        notify_blocked(state, message)
        save_state(state)
        raise RuntimeError(message)


if __name__ == "__main__":
    run()
