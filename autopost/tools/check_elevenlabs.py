"""Read-only check that ELEVENLABS_API_KEY works: plan, credits left, and whether ELEVENLABS_VOICE_ID exists.

  python autopost/tools/check_elevenlabs.py
Writes autopost/test/elevenlabs_check.json. Generates no audio and uses no credits.
"""
import json
import os
from pathlib import Path

import requests

OUT = Path("autopost/test/elevenlabs_check.json")


def main() -> None:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    voice_id = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    h = {"xi-api-key": key}
    result = {"key_present": bool(key), "voice_id_present": bool(voice_id)}
    try:
        s = requests.get("https://api.elevenlabs.io/v1/user/subscription", headers=h, timeout=30)
        if s.ok:
            d = s.json()
            result["plan"] = d.get("tier")
            result["credits_used"] = d.get("character_count")
            result["credits_limit"] = d.get("character_limit")
            result["reset_unix"] = d.get("next_character_count_reset_unix")
            result["can_clone"] = d.get("can_use_instant_voice_cloning")
        else:
            result["subscription_error"] = f"HTTP {s.status_code}: {s.text[:300]}"
        v = requests.get("https://api.elevenlabs.io/v1/voices", headers=h, timeout=30)
        if v.ok:
            voices = v.json().get("voices", [])
            result["cloned_voices"] = [{"id": x["voice_id"], "name": x["name"]} for x in voices if x.get("category") in {"cloned", "professional"}]
            if voice_id:
                result["voice_id_found"] = any(x["voice_id"] == voice_id for x in voices)
        else:
            result["voices_error"] = f"HTTP {v.status_code}: {v.text[:300]}"
    except Exception as exc:
        result["error"] = str(exc)[:500]
    result["ok"] = "subscription_error" not in result and "error" not in result
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
