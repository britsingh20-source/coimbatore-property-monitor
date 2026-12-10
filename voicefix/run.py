"""Speech-to-speech: Bright's own parts -> his ElevenLabs clone (same words, same timing). One request, no retries."""
import os, json, requests, sys
key=os.environ["ELEVENLABS_API_KEY"]; vid=os.environ.get("ELEVENLABS_VOICE_ID") or "YoAVPNGwdX1mWKQvTmFh"
r=requests.post(f"https://api.elevenlabs.io/v1/speech-to-speech/{vid}?output_format=mp3_44100_192",
    headers={"xi-api-key":key},
    files={"audio":("bright_only.wav",open("voicefix/bright_only.wav","rb"),"audio/wav")},
    data={"model_id":"eleven_multilingual_sts_v2","remove_background_noise":"true",
          "voice_settings":json.dumps({"stability":0.5,"similarity_boost":0.85,"style":0.0,"use_speaker_boost":True})},timeout=600)
print("HTTP",r.status_code)
if r.status_code!=200: print(r.text[:800]); sys.exit(1)
open("voicefix/bright_clone.mp3","wb").write(r.content); print("saved",len(r.content))
