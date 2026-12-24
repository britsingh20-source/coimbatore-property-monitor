"""One-time login of Bright's Telegram account for muse_telegram_reader.py.

Step 1: python telegram_user_login.py request --phone +91XXXXXXXXXX   -> Telegram sends a login code
Step 2: python telegram_user_login.py complete --code 12345           -> session saved to private R2
The session and the in-between login state are stored only in R2 (bucket is private), never printed.
If the account has a cloud password (2-step verification), add it as GitHub secret TG_2FA_PASSWORD first.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

import boto3


def _r2():
    return boto3.client(
        "s3",
        endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
        region_name="auto",
    )

SESSION_KEY = "secrets/telegram_user_session.txt"
PENDING_KEY = "secrets/telegram_login_pending.json"


async def main() -> None:
    from telethon import TelegramClient
    from telethon.errors import SessionPasswordNeededError
    from telethon.sessions import StringSession

    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["request", "complete"])
    ap.add_argument("--phone", default="")
    ap.add_argument("--code", default="")
    a = ap.parse_args()
    bucket = os.environ["R2_BUCKET_NAME"]
    r2 = _r2()
    api_id, api_hash = int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"]
    if a.step == "request":
        if not a.phone:
            raise SystemExit("Give the phone number with country code, e.g. +919xxxxxxxxx")
        client = TelegramClient(StringSession(), api_id, api_hash, flood_sleep_threshold=0, connection_retries=3, timeout=20)
        await client.connect()
        sent = await client.send_code_request(a.phone)
        pending = {"phone": a.phone, "hash": sent.phone_code_hash, "session": client.session.save()}
        await client.disconnect()
        r2.put_object(Bucket=bucket, Key=PENDING_KEY, Body=json.dumps(pending).encode())
        print("Login code sent to your Telegram app. Now run the workflow again with step=complete and the code.")
        return
    pending = json.loads(r2.get_object(Bucket=bucket, Key=PENDING_KEY)["Body"].read())
    client = TelegramClient(StringSession(pending["session"]), api_id, api_hash, flood_sleep_threshold=0, connection_retries=3, timeout=20)
    print("Connecting to Telegram...", flush=True)
    await client.connect()
    print(f"Connected. Signing in with a {len(a.code.strip())}-digit code...", flush=True)
    password = os.environ.get("TG_2FA_PASSWORD", "")
    needs_password = bool(pending.get("needs_password"))
    if not needs_password:
        try:
            await client.sign_in(phone=pending["phone"], code=a.code.strip(), phone_code_hash=pending["hash"])
        except SessionPasswordNeededError:
            needs_password = True
    if needs_password:
        if not password:
            pending.update({"needs_password": True, "session": client.session.save()})
            r2.put_object(Bucket=bucket, Key=PENDING_KEY, Body=json.dumps(pending).encode())
            await client.disconnect()
            raise SystemExit("Code accepted. This account has 2-step verification: add GitHub secret "
                             "TG_2FA_PASSWORD, then run step=complete again (no new code needed).")
        await client.sign_in(password=password)
    me = await client.get_me()
    r2.put_object(Bucket=bucket, Key=SESSION_KEY, Body=client.session.save().encode())
    r2.delete_object(Bucket=bucket, Key=PENDING_KEY)
    await client.disconnect()
    print(f"Logged in as {me.first_name}. The Muse reader can now pick up videos from the bot chat.")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=180))
