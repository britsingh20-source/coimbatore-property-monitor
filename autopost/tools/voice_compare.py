"""Make the same line with each Tamil-capable ElevenLabs model, in Tamil script and in Thanglish.

  python autopost/tools/voice_compare.py
Writes autopost/test/voices/<model>-<script>.mp3 and models.json (uses ~2,000 credits).
"""
import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import env, load_config  # noqa: E402

TAMIL = ("கோயம்புத்தூர்ல ஒரு செம வீடு பாக்குறீங்களா? Wait பண்ணுங்க, இந்த villa-வ பாருங்க. "
         "Hall ரொம்ப spacious, kitchen full-ஆ modular. Location-உம் super, main road-க்கு பக்கத்துல. "
         "Details-க்கு screen-ல இருக்குற number-க்கு call பண்ணுங்க.")
THANGLISH = ("Coimbatore la oru semma veedu paakureengala? Wait pannunga, intha villa vaa paarunga. "
             "Hall romba spacious, kitchen full ah modular. Location um super, main road ku pakkathula. "
             "Details ku screen la irukkura number ku call pannunga.")


def main() -> None:
    cfg = load_config()["voice"]
    h = {"xi-api-key": env("ELEVENLABS_API_KEY"), "Content-Type": "application/json"}
    out = Path("autopost/test/voices")
    out.mkdir(parents=True, exist_ok=True)
    resp = requests.get("https://api.elevenlabs.io/v1/models", headers=h, timeout=30)
    models = resp.json() if resp.ok else []
    info = []
    for m in models if isinstance(models, list) else []:
        langs = [l.get("language_id") if isinstance(l, dict) else l for l in m.get("languages", [])]
        info.append({"id": m["model_id"], "name": m.get("name"), "tamil": "ta" in langs,
                     "tts": m.get("can_do_text_to_speech")})
    (out / "models.json").write_text(json.dumps({"status": resp.status_code, "models": info,
                                                  "raw": None if info else resp.text[:500]}, indent=2, ensure_ascii=False), encoding="utf-8")
    picks = [i["id"] for i in info if i["tamil"] and i["tts"]] or [
        "eleven_v4", "eleven_v3", "eleven_multilingual_v2", "eleven_turbo_v2_5", "eleven_flash_v2_5"]
    for mid in picks:
        for tag, text in (("tamil", TAMIL), ("thanglish", THANGLISH)):
            if tag == "thanglish" and mid == "eleven_multilingual_v2":
                continue  # already heard this one
            body = {"text": text, "model_id": mid,
                    "voice_settings": {"stability": 0.5, "similarity_boost": 0.85, "style": 0.3,
                                       "use_speaker_boost": True}}
            if "v2" not in mid:
                body["language_code"] = "ta"
            r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{cfg['voice_id']}",
                              params={"output_format": "mp3_44100_128"}, headers=h, json=body, timeout=180)
            if not r.ok and "language_code" in body:
                body.pop("language_code")
                r = requests.post(f"https://api.elevenlabs.io/v1/text-to-speech/{cfg['voice_id']}",
                                  params={"output_format": "mp3_44100_128"}, headers=h, json=body, timeout=180)
            name = f"{mid}-{tag}"
            if r.ok:
                (out / f"{name}.mp3").write_bytes(r.content)
                print("ok", name)
            else:
                print("fail", name, r.status_code, r.text[:300])
                (out / f"{name}.error.txt").write_text(r.text[:1000])


if __name__ == "__main__":
    main()
