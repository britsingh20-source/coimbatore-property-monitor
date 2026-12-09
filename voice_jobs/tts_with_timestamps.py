"""Generate a voiceover with Bright's ElevenLabs clone, plus character timestamps."""
import base64, json, os, sys, urllib.request

job = sys.argv[1]
cfg = json.load(open("autopost/config/channels.json"))["voice"]
text = open(f"voice_jobs/{job}/script.txt", encoding="utf-8").read().strip()
voice_id = os.environ.get("ELEVENLABS_VOICE_ID") or cfg["voice_id"]
body = {
    "text": text,
    "model_id": cfg["model_id"],
    "language_code": cfg["language_code"],
    "voice_settings": {k: cfg[k] for k in ("stability", "similarity_boost", "style", "speed")},
}
over = f"voice_jobs/{job}/settings.json"
if os.path.exists(over):
    body["voice_settings"].update(json.load(open(over)))
req = urllib.request.Request(
    f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps?output_format=mp3_44100_192",
    data=json.dumps(body).encode(),
    headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "Content-Type": "application/json"},
)
try:
    res = json.load(urllib.request.urlopen(req, timeout=300))
except urllib.error.HTTPError as e:
    print("ElevenLabs error", e.code, e.read().decode()[:500]); sys.exit(1)
open(f"voice_jobs/{job}/voice.mp3", "wb").write(base64.b64decode(res["audio_base64"]))
json.dump(res.get("alignment"), open(f"voice_jobs/{job}/alignment.json", "w"))
print("ok", cfg["voice_name"], len(text), "chars")
