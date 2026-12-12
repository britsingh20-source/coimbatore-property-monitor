"""Text to speech with Bright's clone, same settings as the autopost. One request per line, generated once."""
import os, json, requests, sys
key=os.environ["ELEVENLABS_API_KEY"]; vid=os.environ.get("ELEVENLABS_VOICE_ID") or "YoAVPNGwdX1mWKQvTmFh"
os.makedirs("voicefix/tts",exist_ok=True); bad=0
for ln in json.load(open("voicefix/lines.json")):
    body={"text":ln["text"],"model_id":"eleven_v4","language_code":"ta",
          "voice_settings":{"stability":0.5,"similarity_boost":0.85,"style":0.3,"use_speaker_boost":True,"speed":1.0}}
    u=f"https://api.elevenlabs.io/v1/text-to-speech/{vid}?output_format=mp3_44100_192"
    h={"xi-api-key":key,"Content-Type":"application/json"}
    r=requests.post(u,headers=h,json=body,timeout=180)
    if not r.ok and r.status_code in (400,422):  # model refused language_code (not charged): send without it
        body.pop("language_code"); r=requests.post(u,headers=h,json=body,timeout=180)
    print(ln["name"],"HTTP",r.status_code)
    if not r.ok: print(r.text[:500]); bad+=1; continue
    open(f"voicefix/tts/{ln['name']}.mp3","wb").write(r.content)
sys.exit(1 if bad else 0)
