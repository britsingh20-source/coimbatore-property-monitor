"""Voice Isolator: remove room echo/noise from the original voices (Bright + builder), keeping the real voices. One request."""
import os, requests, sys
r=requests.post("https://api.elevenlabs.io/v1/audio-isolation",headers={"xi-api-key":os.environ["ELEVENLABS_API_KEY"]},
    files={"audio":("full_voice.wav",open("voicefix/full_voice.wav","rb"),"audio/wav")},timeout=900)
print("HTTP",r.status_code)
if r.status_code!=200: print(r.text[:800]); sys.exit(1)
open("voicefix/isolated.mp3","wb").write(r.content); print("saved",len(r.content))
