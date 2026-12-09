"""Read-only: which Instagram account / Facebook page the interior token points to, and token validity."""
import os, requests
G = "https://graph.facebook.com/v23.0"; tok = os.environ["INTERIOR_META_ACCESS_TOKEN"]
ig = requests.get(f"{G}/{os.environ['INTERIOR_IG_USER_ID']}", params={"fields": "username,name,followers_count", "access_token": tok}, timeout=30).json()
print("INSTAGRAM:", {k: ig.get(k) for k in ("username", "name", "followers_count", "error")})
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
c = Credentials(None, refresh_token=os.environ["INTERIOR_YOUTUBE_REFRESH_TOKEN"], token_uri="https://oauth2.googleapis.com/token",
                client_id=os.environ["INTERIOR_YOUTUBE_CLIENT_ID"], client_secret=os.environ["INTERIOR_YOUTUBE_CLIENT_SECRET"])
c.refresh(Request()); print("YOUTUBE token refresh: ok")
