# Adding a property channel (Instagram + YouTube)

Each channel needs its own tokens, saved in its own **GitHub Environment**. Nothing secret goes in the repo or in chat.

## 1. Instagram tokens

1. Make the Instagram account **Professional** (Business or Creator) and link it to its own **Facebook Page**.
2. Open **Graph API Explorer** (developers.facebook.com/tools/explorer), pick your Meta app, and click **Generate Access Token** while logged in as the Page admin. Tick these permissions:
   `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`, `business_management`
3. Make it long-lived: open **Access Token Debugger**, paste the token, click **Extend Access Token**, and copy the new token.
4. In Graph API Explorer, using that long-lived token, run `GET me/accounts`. Find this channel's Page and copy:
   - `access_token` → this is **META_PAGE_ACCESS_TOKEN**. Page tokens made this way don't expire.
   - `id` → this is **META_PAGE_ID**
5. Run `GET <page-id>?fields=instagram_business_account`. The id inside is **META_IG_USER_ID**.

## 2. YouTube tokens

1. In **Google Cloud Console**, use one project for all channels. Enable **YouTube Data API v3**.
2. On the **OAuth consent screen**, set the app to **In production**, not Testing. In Testing mode, tokens stop working after 7 days.
3. Under **Credentials**, create an **OAuth client ID** of type **Web application**. Add this redirect URI: `https://developers.google.com/oauthplayground`
   - Client ID → **YOUTUBE_CLIENT_ID**
   - Client secret → **YOUTUBE_CLIENT_SECRET**
4. Open **OAuth Playground** (developers.google.com/oauthplayground). Click the gear icon, tick **Use your own OAuth credentials**, and paste the client ID and secret.
5. In the scope box, enter both of these:
   `https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly`
   Click **Authorize APIs**, sign in, and **choose this channel** if Google asks. Then click **Exchange authorization code for tokens**.
   - Refresh token → **YOUTUBE_REFRESH_TOKEN** (each channel needs its own)
6. Find the channel ID: **YouTube Studio → Settings → Channel → Advanced settings**. It starts with `UC`. This is not a secret. Send it to Claude.

## 3. Save the secrets in GitHub

Go to repo **Settings → Environments → New environment**. Name it after the channel, e.g. `ch-<name>`. Then add these 6 **Environment secrets**:

| Secret | From |
|---|---|
| META_PAGE_ACCESS_TOKEN | step 1.4 |
| META_PAGE_ID | step 1.4 |
| META_IG_USER_ID | step 1.5 |
| YOUTUBE_CLIENT_ID | step 2.3 |
| YOUTUBE_CLIENT_SECRET | step 2.3 |
| YOUTUBE_REFRESH_TOKEN | step 2.5 |

You don't need to add the R2 secrets again. They're already saved for the whole repo.

## 4. Tell Claude (no secrets here)

- Short channel name, e.g. `vadavallihomes`
- Environment name from step 3
- Instagram username
- YouTube channel ID (`UC…`)
- Phone number, brand line, and the channel's focus (area or property type) for captions

Claude adds these to `config/publish_channels.json`. Before posting, the publisher checks that the tokens belong to that exact Instagram account and YouTube channel. If they don't match, it refuses to post.

## How posting works

Claude pushes a branch `publish/<slug>` containing `inbox/<slug>/video.mp4` and `inbox/<slug>/post.json`. The **Channel Publish** workflow then:
1. posts the Reel, the Story and the YouTube Short
2. saves the result to `data/publish_results/<slug>.json` on `main`
3. deletes the branch, so videos never stay in the repo

Add `"dry_run": true` to `post.json` to test a channel without posting anything.
