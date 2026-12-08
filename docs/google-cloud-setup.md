# Google Cloud setup (Gmail)

This connects **your own Gmail** to the app. It costs nothing: the Gmail API is free, and
Pub/Sub's free tier (10 GB/month) is far more than a personal mailbox uses.

You need about 15 minutes. Steps 1–4 are required; step 5 (push notifications) is optional:
without it, new mail is picked up on a timer (`GMAIL_RECONCILE_INTERVAL_SECONDS`, 2 minutes in
your `.env`).

## 1. Create a project and enable the APIs

1. Open <https://console.cloud.google.com/> and sign in with any Google account.
2. Top bar → project picker → **New project** → name it e.g. `email-automation` → Create. Select it.
3. **APIs & Services → Library**: search **Gmail API** → Enable.
4. (Only for step 5) also enable **Cloud Pub/Sub API**.

## 2. OAuth consent screen

**APIs & Services → OAuth consent screen** (also called *Google Auth Platform*):

1. User type: **External** → Create.
2. App name: anything (e.g. `My Email Assistant`). User support email and developer contact: your email.
3. **Scopes / Data access**: add `https://www.googleapis.com/auth/gmail.modify`.
4. **Audience / Test users**: add your Gmail address.
5. **Publish the app** (Audience → *Publish app* → *In production*). Confirm the warning.
   - Why: in *Testing* mode Google expires refresh tokens after 7 days, so you'd have to
     reconnect every week.
   - Google will **not** verify the app and will show a "Google hasn't verified this app" screen
     when you connect. That's expected for a personal app: click **Advanced → Go to … (unsafe)**.
     Unverified apps are limited to 100 users, which is fine for you.

## 3. OAuth client

**APIs & Services → Credentials → Create credentials → OAuth client ID**:

1. Application type: **Web application**.
2. Authorised redirect URIs: `http://localhost:3000/api/v1/integrations/gmail/callback`
   (must match `GOOGLE_REDIRECT_URI` exactly).
3. Create. Copy the **Client ID** and **Client secret**.

## 4. Put the values in `backend/.env`

```env
GOOGLE_CLIENT_ID=1234567890-abc.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=GOCSPX-...
```

`TOKEN_ENCRYPTION_KEY` is already generated in your `.env`. **Don't change or lose it**: stored
tokens and email bodies are encrypted with it.

Restart the backend so it reads the new values:

```bash
docker compose up -d --force-recreate api worker beat ingest
```

Then open <http://localhost:3000/integrations> → **Connect Gmail** → pick your account → allow.
Make sure the **"Read, compose, and send emails"** box is ticked on Google's consent screen.

Only mail that arrives **after** you connect is processed. By default every reply waits for your
approval (Approvals page) and is also saved as a draft in Gmail.

## 5. (Optional) Instant processing with Pub/Sub

Gmail can notify the app the moment mail arrives. The app *pulls* notifications, so no public URL
is needed.

1. **Pub/Sub → Topics → Create topic**: ID `gmail-notifications` (uncheck "default subscription").
2. Open the topic → **Permissions** (right panel) → **Add principal**:
   `gmail-api-push@system.gserviceaccount.com`, role **Pub/Sub Publisher**. (This lets Gmail
   publish to your topic.)
3. **Subscriptions → Create subscription**: ID `gmail-notifications-pull`, topic above,
   delivery type **Pull**, message retention 1 day. Create.
4. **IAM & Admin → Service accounts → Create service account**: name `email-ingest`.
   Grant role **Pub/Sub Subscriber**. Done.
5. Open the service account → **Keys → Add key → Create new key → JSON**. A file downloads.
   Move it to `backend/secrets/pubsub-key.json` (that folder is git-ignored).
6. Add to `backend/.env` (replace `my-project-id`):

   ```env
   GOOGLE_PUBSUB_TOPIC=projects/my-project-id/topics/gmail-notifications
   GOOGLE_PUBSUB_SUBSCRIPTION=projects/my-project-id/subscriptions/gmail-notifications-pull
   GOOGLE_SERVICE_ACCOUNT_FILE=/app/secrets/pubsub-key.json
   ```

7. `docker compose up -d --force-recreate api worker beat ingest`, then on the Integrations page
   click **Reconnect** once (this registers the Gmail "watch"). The page then shows
   "instant notifications on". The watch is renewed automatically every day.

## Troubleshooting

| Problem | Fix |
|---|---|
| "Gmail isn't set up on the server yet" | `GOOGLE_CLIENT_ID`/`SECRET` missing in `backend/.env`, or containers not restarted |
| `redirect_uri_mismatch` from Google | The redirect URI in the OAuth client must be exactly `http://localhost:3000/api/v1/integrations/gmail/callback` |
| "Google did not return offline access" | Remove the app at <https://myaccount.google.com/permissions>, then connect again |
| Status "Reconnect needed" | You revoked access or the token expired: click **Reconnect** |
| Nothing happens for new mail | Check `docker compose logs worker`; without Pub/Sub, wait up to the reconcile interval or click **Check now** |
| Newsletters aren't answered | Intended: promotions/social/updates tabs, mailing lists and no-reply senders are filtered before any AI call |

## What the app can do with your mailbox

Scope `gmail.modify`: read messages, create drafts, send, and add labels. It cannot delete mail
permanently or change settings. Replies are sent from your address in the original thread. The
app adds `AI/…` labels so you can see in Gmail what it did. Disconnecting revokes the access.
