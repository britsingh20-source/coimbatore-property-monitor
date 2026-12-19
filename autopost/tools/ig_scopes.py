"""Read-only: which permissions each channel token has (debug_token). Prints scopes only, never tokens."""
import json, os, sys
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import load_config  # noqa: E402
G = "https://graph.facebook.com/v26.0"
out = {}
for ch in load_config()["channels"]:
    tok = os.environ.get(ch.get("meta_token_secret", ""), "")
    if not tok:
        out[ch["slug"]] = "no token"; continue
    d = requests.get(f"{G}/debug_token", params={"input_token": tok, "access_token": tok}, timeout=60).json().get("data", {})
    out[ch["slug"]] = {"secret": ch["meta_token_secret"], "type": d.get("type"), "app": d.get("application"), "valid": d.get("is_valid"),
                       "expires": d.get("expires_at"), "scopes": d.get("scopes"), "error": d.get("error")}
Path("autopost/test/ig").mkdir(parents=True, exist_ok=True)
Path("autopost/test/ig/scopes.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out, indent=1))
