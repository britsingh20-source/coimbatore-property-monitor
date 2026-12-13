"""Dry run (posts nothing): pick a trending song the new way and mix it onto an already-rendered no-BGM reel.

  python autopost/tools/trend_preview.py <channel-slug> <job_id>
Writes autopost/test/trend_preview.mp4 and autopost/test/trend_preview.json.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import trending  # noqa: E402
from common import channel, load_config, r2_bucket, r2_client, read_json  # noqa: E402


def main() -> None:
    slug, job_id = sys.argv[1], sys.argv[2]
    cfg = load_config()
    acfg = cfg["trending_audio"]
    state = read_json(ROOT / "state" / "jobs" / f"{job_id}.json", {})
    out_dir = ROOT / "test"
    out_dir.mkdir(exist_ok=True)
    nobgm = out_dir / "nobgm.mp4"
    r2_client().download_file(r2_bucket(), state["r2_final_nobgm"], str(nobgm))
    pool = trending.candidates(channel(cfg, slug), acfg, set())
    report = {"job": job_id, "candidates": [{k: c[k] for k in ("title", "artist", "query")} for c in pool[:12]]}
    t = trending.choose(channel(cfg, slug), acfg, set(), out_dir)
    if t:
        vol = trending.volume_for(t["lufs"], float(acfg.get("gap_db", 20)), int(acfg.get("max_volume", 100)))
        trending.mix_preview(nobgm, t["file"], vol, out_dir / "trend_preview.mp4")
        report["picked"] = {"title": t["title"], "artist": t["artist"], "lufs": t["lufs"], "volume": vol,
                            "voice_lufs": round(trending.loudness(nobgm), 1),
                            "old_volume_12_would_be_db_under_voice": round(-14 - (t["lufs"] + 20 * __import__("math").log10(0.12)), 1)}
        d = out_dir
        trending.mix_variant(nobgm, t["file"], t["lufs"], d / "mix_A.mp4", polish=True, duck=False, gap_lufs=0,
                             flat_volume=10)
        trending.mix_variant(nobgm, t["file"], t["lufs"], d / "mix_B.mp4", polish=True, duck=True, gap_lufs=-22)
        trending.mix_variant(nobgm, t["file"], t["lufs"], d / "mix_C.mp4", polish=True, duck=True, gap_lufs=-18)
        report["variants"] = {"A": "Instagram style: flat song volume 10, voice steadied",
                              "B": "our mix: song rises in pauses (-22), dips under voice, voice steadied",
                              "C": "our mix: like B, song louder in pauses (-18)"}
        t["file"].unlink()
    nobgm.unlink()
    (out_dir / "trend_preview.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
