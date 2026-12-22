# Autopost: 4 property channels, 6 reels a day

Channels, in rotation order: **Kathavu En → VeeduCBE7 → Veedu Vaanga → SmartBuyCart7**.
Slots (IST): 07:00 · 10:00 · 13:00 · 18:00 · 20:00 · 21:30. Each channel posts 1–2 times a day.

## Daily flow

1. Bright uploads the 10-second Gemini clips in a new Claude chat, each with its Gemini prompt.
2. Claude writes the job for each clip (channel from `tools/next_channels.py`, Thanglish voice script with a hook and
   turns near 5–6 s and 11–12 s, caption, YouTube title) and pushes a branch `autopost/<batch>` holding
   `autopost/inbox/<job_id>/clip.mp4` + `job.json`.
3. **Autopost - edit clips** runs: ElevenLabs voice → clip slowed to the voice's length with smooth slow motion →
   zoom punch, whoosh and text pop at each turn → glowing number tags → `preview.mp4` committed to the branch.
4. Claude shows the previews in chat. Bright approves or asks for changes. A change = edit `job.json`, bump `revision`, push again.
5. Claude sets approved jobs to `"status": "approved"` (with `approved_at`) in `autopost/state/jobs/<job_id>.json` on main.
6. **Autopost - post approved reels** (every 30 min) posts the oldest approved reel when a slot is due:
   Instagram Reel, Facebook Reel, YouTube Short (marked as AI/synthetic). Done batch branches are deleted.

## Muse videos (from 21 Dec 2026)

Muse makes the video from the @cbepropertyprompts post. Bright sends it to the Telegram bot with caption
`VIDEO_ID: <id>` (the id is the start of the prompt file name, `<id>-gemini-veo-prompt.txt`). Without an ID,
`muse_match.py` matches it from Muse's own voice + 3 frames against all pending prompts (Gemini, 0.8+ confidence);
if unsure it stays parked. Workflow **Muse - match a parked video** re-runs that for any R2 key.
`telegram_r2_ingest.py` parks it in R2 `muse-inbox/<id>.mp4`. The old R2 publisher never touches `muse-inbox/`,
so it is never posted with Muse's own sound. Only `MANUAL_PUBLISH` videos still go to `social-ready/`.

In Claude chat, Claude reads `data/telegram_ingest_state.json` for new `muse-inbox/` files, opens the prompt job
`data/video_jobs/<id>.json`, writes the voice script as usual, and pushes only `job.json` with
`"clip_r2_key": "muse-inbox/<id>.mp4"` (no clip.mp4). process_inbox.py downloads the clip; edit.py uses only its
picture, so Muse's sound is replaced by the voice and BGM.

## job.json

```json
{
  "job_id": "20261208-01",
  "revision": 1,
  "batch": "20261208",
  "channel": "kathavu-en",
  "voice_text": "Saravanampatti-la 2 crore-kulla 3500 sq.ft veedu? Possible-aa? ... Aana wait... ",
  "turns": [{"at_text": "Aana wait", "text": "WAIT…"}, {"at_text": "Innoru vishayam", "text": "EAST FACING!"}],
  "caption": "…",
  "yt_title": "…",
  "yt_description": "…",
  "hook": {"type": "price-shock", "angle": "family", "format": "twist-reveal"},
  "property": {"location": "Keeranatham, Saravanampatti", "bhk": "3", "price": "1.98 CR"}
}
```

`turns[].at_text` is found in ElevenLabs' timing data, so the zoom/whoosh/text land exactly on those words.
(`"t": 5.5` seconds also works.)

## GitHub secrets to add (Settings → Secrets and variables → Actions)

| Secret | For |
|---|---|
| `ELEVENLABS_API_KEY` | Voice |
| `ELEVENLABS_VOICE_ID` | Bright's cloned voice (or put it in `config/channels.json` → `voice.voice_id`) |
| `KATHAVU_META_TOKEN`, `KATHAVU_PAGE_ID`, `KATHAVU_IG_USER_ID`, `KATHAVU_YT_REFRESH_TOKEN` | Kathavu En |
| `VEEDUCBE7_META_TOKEN`, `VEEDUCBE7_PAGE_ID`, `VEEDUCBE7_IG_USER_ID`, `VEEDUCBE7_YT_REFRESH_TOKEN` | VeeduCBE7 |
| `VAANGA_META_TOKEN`, `VAANGA_PAGE_ID`, `VAANGA_IG_USER_ID`, `VAANGA_YT_REFRESH_TOKEN` | Veedu Vaanga |
| `UVP_META_TOKEN`, `UVP_YT_CLIENT_ID`, `UVP_YT_CLIENT_SECRET`, `UVP_YT_REFRESH_TOKEN` | Ungal Veetu Pillai (own OAuth client "Ungal Veetu Pillai YouTube autopost") |
| existing `META_PAGE_ACCESS_TOKEN`, `META_PAGE_ID`, `META_IG_USER_ID`, `YOUTUBE_REFRESH_TOKEN` | SmartBuyCart7 |
| existing `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `R2_*` | shared |

YouTube: each channel's refresh token must come from the Google Cloud OAuth app set to **In production**
(tokens from an app in "Testing" expire after 7 days). One project allows about 6 uploads a day.

## Number tags

`assets/overlays/<slug>.png` (full 1080×1920 transparent). Redraw after changing a number, colour or the
bottom badge position: `python autopost/tools/render_overlays.py --bottom-right 30 --bottom 30`.

## Hook variety

`state/hook_log.json` lists each video's hook type, angle and format per channel. Before writing a script, Claude
avoids the channel's last 10 hooks, the same hook type on two channels on one day, and the same format twice in a row.

## Muse delivers through the bot (from 22 Dec 2026)

Muse sends muted videos *through* Bright's bot (caption: "<area> <type> Rs<price> | @<channel> | Video ID: <uuid> |
muted - awaiting visual approval"). A bot never receives its own messages, so `muse_telegram_reader.py` (workflow
**Muse - pick up videos from Telegram**, every 10 min) reads that one chat as Bright's Telegram account
(Telethon session kept only in private R2 `secrets/telegram_user_session.txt`, created once by workflow
**Telegram - log in Muse reader**). It matches the caption to the prompt (`muse_match.match_caption`, channel-posted
prompts first), saves `muse-inbox/<VIDEO_ID>.mp4`, and records it with `muse_channel_hint` (Muse's channel pick).
The Claude voiceover check does the rest. Secrets needed: TG_API_ID, TG_API_HASH, TG_PHONE (+ TG_2FA_PASSWORD).
