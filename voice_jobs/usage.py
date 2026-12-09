"""Read ElevenLabs subscription usage and the latest history items (no audio is generated)."""
import json, os, urllib.request
H = {"xi-api-key": os.environ["ELEVENLABS_API_KEY"]}
get = lambda u: json.load(urllib.request.urlopen(urllib.request.Request(u, headers=H), timeout=60))
sub = get("https://api.elevenlabs.io/v1/user/subscription")
try:
    hist = get("https://api.elevenlabs.io/v1/history?page_size=8").get("history", [])
except Exception as e:
    print("history not readable with this key:", e); hist = []
out = {"tier": sub.get("tier"), "character_count": sub.get("character_count"), "character_limit": sub.get("character_limit"),
       "next_reset_unix": sub.get("next_character_count_reset_unix"),
       "recent": [{"date_unix": h.get("date_unix"), "model": h.get("model_id"), "chars_text": len(h.get("text") or ""),
                   "used": (h.get("character_count_change_to") or 0) - (h.get("character_count_change_from") or 0),
                   "text_start": (h.get("text") or "")[:40]} for h in hist]}
json.dump(out, open("voice_jobs/usage.json", "w"), indent=1); print(json.dumps(out, indent=1))
