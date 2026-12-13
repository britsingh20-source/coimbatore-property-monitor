"""Trending song chosen at RENDER time (not at post time), so Bright hears the real mix in the preview.

Flow:
  1. Search Instagram's Audio API (licensed tracks), prefer instrumentals (sung songs fight the voiceover).
  2. Download the track's preview (download_url) and measure its loudness (LUFS).
  3. Work out audio_volume (1-100) so the song sits `gap_db` below our voice (voice is mastered to -14 LUFS).
  4. Mix that song at that level onto the no-BGM render -> preview.mp4 (what the Instagram Reel will sound like).
  5. post.py later attaches the SAME audio_id with the SAME audio_volume (Instagram does the real mix).

The song itself is never baked into a posted file: Instagram attaches it by audio_id, which keeps the reel
linked to the trending sound and keeps it licensed. The downloaded copy is only for the preview.
"""
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import requests

from common import env

GRAPH = "https://graph.facebook.com/v22.0"
VOICE_LUFS = -14.0  # edit.py masters the voice track to this
INSTRUMENTAL_WORDS = re.compile(r"instrumental|piano|bgm|lofi|lo-fi|flute|violin|veena|guitar|beats|ambient|theme|karaoke",
                                re.I)


def _search(ch: dict, query: str) -> list[dict]:
    token = env(ch["meta_token_secret"])
    ig = ch.get("ig_user_id") or env(ch["ig_user_id_secret"])
    params = {"audio_type": "music", "user_id": ig, "access_token": token}
    if query:
        params["search_query"] = query
    r = requests.get(f"{GRAPH}/ig_audio", params=params, timeout=30)
    d = r.json()
    if not r.ok or "error" in d:
        raise RuntimeError(f"ig_audio {r.status_code}: {json.dumps(d)[:600]}")
    return d.get("audio", [])


def candidates(ch: dict, acfg: dict, exclude: set[str]) -> list[dict]:
    """Trending tracks, instrumentals first, without recent repeats."""
    max_s = float(acfg.get("max_seconds", 400))
    seen, inst, sung = set(), [], []
    for q in acfg.get("queries", ["tamil"]):
        try:
            found = _search(ch, q)
        except Exception as exc:
            print("audio search failed:", exc, file=sys.stderr)
            continue
        for a in found[: int(acfg.get("top_n", 10))]:
            aid = a.get("audio_id")
            if not aid or aid in seen or aid in exclude or not a.get("download_url"):
                continue
            if a.get("duration_in_ms", 0) / 1000 > max_s:
                continue
            seen.add(aid)
            item = {"audio_id": aid, "title": a.get("title"), "artist": a.get("display_artist"), "query": q,
                    "download_url": a["download_url"]}
            (inst if INSTRUMENTAL_WORDS.search(f"{a.get('title', '')}") else sung).append(item)
    return inst + ([] if acfg.get("instrumental_only", True) else sung)


def loudness(path: Path) -> float:
    """Integrated loudness (LUFS) of an audio/video file."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                        "loudnorm=I=-14:print_format=json", "-f", "null", "-"], capture_output=True, text=True)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p.stderr)
    if not m:
        raise RuntimeError("could not measure loudness")
    return float(json.loads(m.group(0))["input_i"])


def volume_for(song_lufs: float, gap_db: float, max_volume: int = 100) -> int:
    """Instagram audio_volume (1-100, treated as linear %) that puts the song gap_db under the voice.
    Instagram does not document its scale, and 12 already sounded too loud to Bright, so max_volume caps it."""
    gain_db = (VOICE_LUFS - gap_db) - song_lufs
    return max(1, min(int(max_volume), round(100 * 10 ** (gain_db / 20))))


def choose(ch: dict, acfg: dict, exclude: set[str], work: Path, keep: dict | None = None) -> dict | None:
    """Pick a track (or reuse `keep`), download it, measure it. Returns the track dict with `file` and `lufs`."""
    pool = candidates(ch, acfg, exclude)
    if keep:  # a re-render keeps its song if Instagram still lists it
        pool = [c for c in pool if c["audio_id"] == keep.get("audio_id")] + pool
    for c in pool:
        f = work / f"trend-{c['audio_id']}.m4a"
        try:
            r = requests.get(c["download_url"], timeout=60)
            r.raise_for_status()
            f.write_bytes(r.content)
            c["lufs"] = round(loudness(f), 1)
        except Exception as exc:
            print(f"track {c['audio_id']} unusable:", exc, file=sys.stderr)
            continue
        if not math.isfinite(c["lufs"]) or c["lufs"] < -60:
            continue
        c["file"] = f
        return c
    return None


def mix_preview(nobgm: Path, song: Path, volume: int, out: Path) -> None:
    """The no-BGM reel + the song at Instagram's audio_volume (linear %), looped and faded like a reel."""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                "default=nw=1:nk=1", str(nobgm)], capture_output=True, text=True, check=True).stdout)
    fo = max(0.0, dur - 1.0)
    graph = (f"[1:a]atrim=0:{dur:.2f},asetpts=PTS-STARTPTS,volume={volume / 100:.4f},"
             f"afade=t=out:st={fo:.2f}:d=1.0[m];"
             f"[0:a][m]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[a]")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(nobgm),
                    "-stream_loop", "-1", "-i", str(song), "-filter_complex", graph,
                    "-map", "0:v", "-map", "[a]", "-t", f"{dur:.2f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", str(out)], check=True)


# ---- mix variants (for comparing by ear) ----
VOICE_POLISH = ("acompressor=threshold=-22dB:ratio=3:attack=5:release=120:makeup=2,"
                "equalizer=f=3000:t=q:w=1:g=2,loudnorm=I=-14:TP=-1.5:LRA=7")
MUSIC_ROOM = "highpass=f=60,equalizer=f=250:t=q:w=1:g=-3,equalizer=f=2500:t=q:w=1.5:g=-5"


def mix_variant(nobgm: Path, song: Path, song_lufs: float, out: Path, *, polish: bool, duck: bool,
                gap_lufs: float, flat_volume: int | None = None) -> None:
    """polish: steady the voice. duck: music rises in the pauses and dips under the voice (only possible
    when WE mix the song in; Instagram's attach is one flat volume). gap_lufs: music level in the pauses."""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                "default=nw=1:nk=1", str(nobgm)], capture_output=True, text=True, check=True).stdout)
    fo = max(0.0, dur - 1.2)
    v = "[0:a]" + (VOICE_POLISH if polish else "anull")
    if flat_volume is not None:
        gain = f"volume={flat_volume / 100:.4f}"
    else:
        gain = f"volume={gap_lufs - song_lufs:.1f}dB"
    m = (f"[1:a]atrim=0:{dur:.2f},asetpts=PTS-STARTPTS,{MUSIC_ROOM if duck else 'anull'},{gain},"
         f"afade=t=in:d=0.8,afade=t=out:st={fo:.2f}:d=1.2")
    if duck:
        g = (f"{v},asplit=2[v][sc];{m}[mr];"
             "[mr][sc]sidechaincompress=threshold=0.015:ratio=10:attack=30:release=450:knee=4[m];"
             "[v][m]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[a]")
    else:
        g = f"{v}[v];{m}[m];[v][m]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95[a]"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(nobgm),
                    "-stream_loop", "-1", "-i", str(song), "-filter_complex", g, "-map", "0:v", "-map", "[a]",
                    "-t", f"{dur:.2f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                    str(out)], check=True)
