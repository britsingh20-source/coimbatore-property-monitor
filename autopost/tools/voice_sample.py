"""Make a short test voiceover in the cloned voice, with the same bass EQ the videos use.

  python autopost/tools/voice_sample.py
Writes autopost/test/voice_sample.mp3 (uses ~250 ElevenLabs credits).
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import load_config  # noqa: E402
from edit import elevenlabs_voice  # noqa: E402

TEXT = ("Coimbatore la oru semma veedu paakureengala? Wait pannunga, intha villa vaa paarunga. "
        "Hall romba spacious, kitchen full ah modular. Location um super, main road ku pakkathula. "
        "Details ku screen la irukkura number ku call pannunga.")


def main() -> None:
    cfg = load_config()
    out = Path("autopost/test/voice_sample.mp3")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "raw.mp3"
        al = elevenlabs_voice(TEXT, cfg["voice"], raw)
        Path("autopost/test/voice_timing.json").write_text(
            '{"model": "%s", "timed_chars": %d}\n' % (cfg["voice"].get("model_id"), len(al.get("characters") or [])))
        eq = cfg["edit"].get("voice_eq", "")
        af = (eq + "," if eq else "") + "loudnorm=I=-14:TP=-1.5"
        if not shutil.which("ffmpeg"):
            shutil.copyfile(raw, out)  # no ffmpeg on this runner: save the plain voice
            print("wrote", out, "(no EQ)")
            return
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af", af, "-b:a", "160k", str(out)], check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
