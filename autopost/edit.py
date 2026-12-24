"""Turn one 8-10 s Gemini clip into a finished reel.

Steps: ElevenLabs voice (with per-character timestamps) -> slow the clip so it lasts exactly as long
as the voice -> smooth slow motion -> zoom punch + whoosh + text pop at each turn -> number tags ->
loudness-normalised MP4 (1080x1920, 30 fps).

  python autopost/edit.py --job inbox/<job_id>/job.json --clip inbox/<job_id>/clip.mp4 --out final.mp4
  (testing without ElevenLabs: add --voice-file some.mp3; turns then need "t" seconds)
"""
import argparse
import base64
import os
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

from common import ROOT, channel, env, load_config, probe_duration

FONT = ROOT / "assets/fonts/Montserrat-Black.ttf"
WHOOSH = ROOT / "assets/sfx/whoosh.wav"
MUSIC_DIR = ROOT / "assets/music"


def resolve_voice_id(vcfg: dict) -> str:
    """voice_id from config or secret; otherwise find the cloned voice by its name in the account."""
    vid = vcfg.get("voice_id") or os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if vid:
        return vid
    name = vcfg.get("voice_name", "").strip().lower()
    r = requests.get("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": env("ELEVENLABS_API_KEY")}, timeout=30)
    r.raise_for_status()
    for v in r.json().get("voices", []):
        if v.get("name", "").strip().lower() == name:
            return v["voice_id"]
    raise RuntimeError(f"No ElevenLabs voice named {name!r} found")


def elevenlabs_voice(text: str, vcfg: dict, out_mp3: Path) -> dict:
    """Generate the voice and return the character alignment (start time of every character)."""
    voice_id = resolve_voice_id(vcfg)
    body = {
        "text": text,
        "model_id": vcfg.get("model_id", "eleven_v4"),
        "voice_settings": {
            "stability": vcfg.get("stability", 0.5),
            "similarity_boost": vcfg.get("similarity_boost", 0.85),
            "style": vcfg.get("style", 0.3),
            "use_speaker_boost": True,
            "speed": vcfg.get("speed", 1.0),
        },
    }
    if vcfg.get("language_code"):
        body["language_code"] = vcfg["language_code"]

    def call(b):
        return requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": env("ELEVENLABS_API_KEY"), "Content-Type": "application/json"},
            json=b, timeout=180)

    r = call(body)
    if not r.ok and "language_code" in body:  # some models refuse language_code; retry without it
        body.pop("language_code")
        r = call(body)
    if not r.ok:
        raise RuntimeError(f"ElevenLabs HTTP {r.status_code}: {r.text[:800]}")
    data = r.json()
    out_mp3.write_bytes(base64.b64decode(data["audio_base64"]))
    return data.get("normalized_alignment") or data.get("alignment") or {}


def turn_times(turns: list, text: str, alignment: dict, voice_start: float) -> list:
    """Each turn either gives "t" (seconds in the final video) or "at_text" (words in the script)."""
    chars = alignment.get("characters") or []
    starts = alignment.get("character_start_times_seconds") or []
    spoken = "".join(chars)
    result = []
    for turn in turns:
        t = turn.get("t")
        phrase = turn.get("at_text", "")
        if phrase and spoken:
            idx = spoken.lower().find(phrase.lower())
            if idx >= 0 and idx < len(starts):
                t = starts[idx] + voice_start
        if t is None:
            raise RuntimeError(f"Turn {turn} has no 't' and its at_text was not found in the voice")
        result.append({"t": round(float(t), 2), "text": turn.get("text", "")})
    return result


def build_filter(slow: float, total: float, cfg_edit: dict, overlay_idx: int, turns: list, tmp: Path,
                 covers: list | None = None) -> str:
    fps = int(cfg_edit.get("fps", 30))
    mode = cfg_edit.get("interpolation", "mci")
    if mode == "rife":  # input 0 is already the AI slow-motion video at the final speed and fps
        head = "[0:v]setpts=PTS-STARTPTS"
    elif mode == "mci":
        smooth = f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    else:
        smooth = f"framerate=fps={fps}"
    if mode != "rife":
        head = ""
    zoom_terms = "+".join(f"0.10*max(0\\,1-abs(it-{tr['t']:.2f})/0.35)" for tr in turns) or "0"
    chain = [
        head if mode == "rife" else f"[0:v]setpts={slow:.4f}*PTS,{smooth}",
        "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1",
        # job "cover_boxes": [[x, y, w, h], ...] in the 1080x1920 frame, e.g. a wrong phone number burnt into a Muse clip
        *[f"delogo=x={int(b[0])}:y={int(b[1])}:w={int(b[2])}:h={int(b[3])}" for b in (covers or [])],
        *([f"zoompan=z='1+{zoom_terms}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=1080x1920:fps={fps}"]
          if cfg_edit.get("zoom_punch", False) else []),
        f"tpad=stop_mode=clone:stop_duration={total:.2f},trim=duration={total:.2f}[v0]",
    ]
    graph = [",".join(chain), f"[v0][{overlay_idx}:v]overlay=0:0:format=auto[v1]"]
    last = "v1"
    for i, tr in enumerate(turns if cfg_edit.get("text_pop", False) else []):
        if not tr["text"]:
            continue
        tf = tmp / f"turn{i}.txt"
        tf.write_text(tr["text"], encoding="utf-8")
        t0 = tr["t"]
        # fit the text inside ~960 px: Montserrat Black is ~0.78 em wide per capital letter
        full = max(60, min(130, int(960 / (0.78 * max(1, len(tr["text"]))))))
        start = int(full * 0.5)
        size = f"if(lt(t-{t0:.2f}\\,0.12)\\,{start}+(t-{t0:.2f})/0.12*{full - start}\\,{full})"
        graph.append(
            f"[{last}]drawtext=fontfile='{FONT}':textfile='{tf}':fontsize='{size}':fontcolor=#ffd23f:"
            f"borderw=9:bordercolor=black@0.85:shadowcolor=black@0.6:shadowx=0:shadowy=6:"
            f"x=(w-text_w)/2:y=h*0.40-text_h/2:enable='between(t\\,{t0:.2f}\\,{t0 + 1.0:.2f})'[t{i}]"
        )
        last = f"t{i}"
    graph.append(f"[{last}]format=yuv420p[vout]")
    return ";".join(graph)


def render(job: dict, clip: Path, out: Path, voice_file: Path | None = None) -> dict:
    cfg = load_config()
    ch = channel(cfg, job["channel"])
    ed = cfg["edit"]
    overlay = ROOT / "assets/overlays" / f"{ch['slug']}.png"
    voice_start = float(ed.get("voice_start_s", 0.25))
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        voice = tmp / "voice.mp3"
        alignment = {}
        if voice_file:
            voice.write_bytes(Path(voice_file).read_bytes())
        else:
            alignment = elevenlabs_voice(job["voice_text"], cfg["voice"], voice)
        voice_len = probe_duration(voice)
        clip_len = probe_duration(clip)
        total = voice_start + voice_len + float(ed.get("tail_s", 0.6))
        slow = max(float(ed["min_slow"]), min(float(ed["max_slow"]), total / clip_len))
        turns = turn_times(job.get("turns", []), job["voice_text"], alignment, voice_start)

        src = clip
        if ed.get("interpolation") == "rife":
            src = tmp / "smooth.mp4"
            subprocess.run([sys.executable, str(ROOT / "smooth.py"), "--clip", str(clip), "--slow", f"{slow:.4f}",
                            "--fps", str(ed.get("fps", 30)), "--duration", f"{min(total, clip_len * slow):.2f}",
                            "--threads", str(os.cpu_count() or 4), "--out", str(src)], check=True)
        inputs = ["-i", str(src), "-i", str(voice), "-i", str(WHOOSH), "-loop", "1", "-i", str(overlay)]
        music = sorted([*MUSIC_DIR.glob("*.mp3"), *MUSIC_DIR.glob("*.m4a"), *MUSIC_DIR.glob("*.wav")])
        if music:
            pick = music[int(job.get("music_index", 0)) % len(music)]
            inputs += ["-stream_loop", "-1", "-i", str(pick)]
        vgraph = build_filter(slow, total, ed, 3, turns, tmp, job.get("cover_boxes"))

        veq = ed.get("voice_eq", "")
        veq = f",{veq}" if veq else ""
        vsplit = ",asplit=2[va][vsc]" if music else "[va]"
        audio = [f"[1:a]adelay={int(voice_start * 1000)}:all=1,volume=1.0{veq}{vsplit}"]
        mix = ["[va]"]
        for i, tr in enumerate(turns if ed.get("whoosh", True) else []):
            d = max(0, int((tr["t"] - 0.18) * 1000))
            audio.append(f"[2:a]adelay={d}:all=1,volume=0.55[w{i}]")
            mix.append(f"[w{i}]")
        if music:
            fo = max(0.0, total - 1.2)
            audio.append(f"[4:a]atrim=0:{total:.2f},asetpts=PTS-STARTPTS,volume={ed.get('music_volume', 0.10)},"
                         f"afade=t=in:d=0.6,afade=t=out:st={fo:.2f}:d=1.2[mraw]")
            # duck: music dips while the voice speaks, comes back up in the gaps
            audio.append("[mraw][vsc]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[mu]")
            mix.append("[mu]")
        audio.append(f"{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first,"
                     f"apad,atrim=0:{total:.2f},loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout]")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs,
               "-filter_complex", vgraph + ";" + ";".join(audio),
               "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.2f}",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(ed.get("fps", 30)),
               "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True)
        nobgm = None
        if music and ed.get("ig_nobgm_version", True):
            # Instagram reel copy without the BGM: Instagram adds a trending song at post time instead
            nobgm = out.with_name(out.stem + "-nobgm.mp4")
            a2 = [audio[0].replace(vsplit, "[va]")] + [x for x in audio[1:] if "[mraw]" not in x and "[mu]" not in x]
            m2 = [m for m in mix if m != "[mu]"]
            a2 = [x for x in a2 if "amix" not in x]
            a2.append(f"{''.join(m2)}amix=inputs={len(m2)}:normalize=0:duration=first,"
                      f"apad,atrim=0:{total:.2f},loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout]")
            cmd2 = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(out), "-i", str(voice),
                    "-i", str(WHOOSH), "-filter_complex", ";".join(a2), "-map", "0:v", "-map", "[aout]",
                    "-t", f"{total:.2f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                    str(nobgm)]
            subprocess.run(cmd2, check=True)
    return {"channel": ch["slug"], "slow_factor": round(slow, 3), "voice_seconds": round(voice_len, 2),
            "video_seconds": round(total, 2), "turns": turns, "nobgm_file": nobgm.name if nobgm else None}


def revisual(job: dict, clip: Path, out: Path, old_final: Path, old_nobgm: Path | None, old_render: dict) -> dict:
    """Re-render only the picture (e.g. after adding cover_boxes) and keep the audio of an earlier revision,
    so the ElevenLabs voice is not generated again (Bright: generate the voice once)."""
    cfg = load_config()
    ch = channel(cfg, job["channel"])
    ed = cfg["edit"]
    overlay = ROOT / "assets/overlays" / f"{ch['slug']}.png"
    total = probe_duration(old_final)
    clip_len = probe_duration(clip)
    slow = float(old_render.get("slow_factor") or max(float(ed["min_slow"]), min(float(ed["max_slow"]), total / clip_len)))
    turns = old_render.get("turns", [])
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        src = clip
        if ed.get("interpolation") == "rife":
            src = tmp / "smooth.mp4"
            subprocess.run([sys.executable, str(ROOT / "smooth.py"), "--clip", str(clip), "--slow", f"{slow:.4f}",
                            "--fps", str(ed.get("fps", 30)), "--duration", f"{min(total, clip_len * slow):.2f}",
                            "--threads", str(os.cpu_count() or 4), "--out", str(src)], check=True)
        vgraph = build_filter(slow, total, ed, 1, turns, tmp, job.get("cover_boxes"))
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-loop", "1",
                        "-i", str(overlay), "-i", str(old_final), "-filter_complex", vgraph,
                        "-map", "[vout]", "-map", "2:a", "-t", f"{total:.2f}",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-r", str(ed.get("fps", 30)),
                        "-c:a", "copy", "-movflags", "+faststart", str(out)], check=True)
        nobgm = None
        if old_nobgm and old_nobgm.exists():
            nobgm = out.with_name(out.stem + "-nobgm.mp4")
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(out), "-i", str(old_nobgm),
                            "-map", "0:v", "-map", "1:a", "-t", f"{total:.2f}", "-c", "copy",
                            "-movflags", "+faststart", str(nobgm)], check=True)
    return {"channel": ch["slug"], "slow_factor": round(slow, 3), "voice_seconds": old_render.get("voice_seconds"),
            "video_seconds": round(total, 2), "turns": turns, "nobgm_file": nobgm.name if nobgm else None,
            "audio_from_revision": int(job["reuse_audio_revision"])}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--clip", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice-file", default="")
    a = ap.parse_args()
    job = json.loads(Path(a.job).read_text(encoding="utf-8"))
    info = render(job, Path(a.clip), Path(a.out), Path(a.voice_file) if a.voice_file else None)
    print(json.dumps(info, ensure_ascii=False))


if __name__ == "__main__":
    main()
