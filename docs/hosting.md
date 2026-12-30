# Private hosting

How to put Veytrix on Railway for one owner. Paper trading only. ADR 0003 has the reasons.

Never paste a key into a chat, a commit, or a file in this folder. Type it into Railway.

## Before the first deploy

1. **Review and merge the pull request.** Railway builds from `main`.
2. **Replace the Alpaca keys.** In Alpaca, revoke the old paper pair, because it was once pasted into a chat. Create a new **paper** pair. Do not create live keys.
3. **Update the Railway CLI** to 5.42.1 or newer. This config does not work with older versions.
4. **Set a usage limit** in Railway, under workspace usage. It covers the whole workspace, including your other projects, so choose a figure that leaves room for them.

## Create the project

This starts billing, so it needs your approval first.

1. Create an empty Railway project named `veytrix`, separate from your other projects, and link this folder to it.
2. Run `npm ci` in `.railway`, then `railway config plan`. Expect four additions: `postgres`, `api`, `worker`, and `web`.
3. After you approve the plan, apply it.
4. Give **web** a Railway domain on port 8080. Do not give `api` or `worker` one.
5. In **postgres**, remove the public TCP proxy if there is one.

## Enter the secrets

Create the login first, as described in "Signing in" below. It gives you the first two values.

| Service        | Variable                      | Value                                                   |
| -------------- | ----------------------------- | ------------------------------------------------------- |
| api            | `VEYTRIX_OWNER_PASSWORD_HASH` | From the script                                         |
| api            | `VEYTRIX_OWNER_TOTP_SECRET`   | From the script                                         |
| api and worker | `ANTHROPIC_API_KEY`           | Your Anthropic key                                      |
| worker         | `ALPACA_PAPER_API_KEY`        | New paper key                                           |
| worker         | `ALPACA_PAPER_SECRET_KEY`     | New paper secret                                        |
| worker         | `VEYTRIX_SEC_CONTACT`         | An email address. The SEC asks each client to send one. |

Mark each one as sealed, then deploy. Until the login values and the web domain exist, the API refuses to start. That is deliberate.

## Signing in

### First setup, once

Have your phone and the Railway page for the **api** service ready.

1. Open the Mac's **Terminal** app and a new window. Do not use an editor's built-in terminal, because it can keep a copy of the screen.
2. Run:

   ```bash
   cd ~/Developer/veytrix-hosted
   .venv/bin/python scripts/create_owner_login.py
   ```

3. Choose a password of at least 14 characters and save it in your password manager.
4. Scan the QR code with your phone. The iPhone camera offers to add it to Passwords. Google Authenticator and similar apps also work.
5. Type the 6-digit code that the phone shows. The QR code is then erased, along with that window's history.
6. Paste the two values into Railway when the script asks. It puts each one on the clipboard.

The QR code holds the key to your login. Do not photograph it, share the screen, or record it. If you cannot scan it, the same key is on the clipboard to paste into the app.

### Every time after that

1. Open the site.
2. Enter your password. Your password manager can fill it in.
3. Enter the 6-digit code from the app, then choose **Sign in**.

Each code works once and changes every 30 seconds. You stay signed in for up to 7 days, or until 24 hours pass without use. **Sign out** ends it at once.

### Optional Google, Apple, and phone sign-in

These methods replace the password step after provider setup; the Veytrix
authenticator is still required. They stay hidden until the API has complete
provider credentials and the exact owner allowlist. See
[owner sign-in setup](owner-sign-in.md) for callback URLs, required variables,
Apple subject enrollment, six-digit Twilio Verify setup, and verification steps.

## Check it

1. Signed out, `https://<your domain>/api/v1/diagnostics` answers 401.
2. Sign in from your phone with the Mac off.
3. The Sanctum page shows Crypto, Stock and ETF with a source and a date.
4. Restart the worker. The desks report again within a minute.
5. Sign in with a made-up `X-Real-IP` header, then check that the stored attempt used your real address. If it did not, sign-in limits can be dodged. This live Railway check has not been run.
6. Restore one database backup into a scratch database, so you know that it works.

## How the database is updated

Before a new `api` version starts, Railway runs `alembic upgrade head` from that version's image. If that fails, or takes more than 5 minutes, the new version does not start and the old one keeps running. The worker waits for its tables.

A merged migration changes the live database without asking again, so read it before you merge. A failed migration undoes itself. One that succeeds but is wrong needs a backup restore.

Railway creates Postgres 18. CI and Compose use 16, and the tests pass on both.

## If something goes wrong

- **A deploy stops at the pre-deploy step:** the `api` deploy log has the reason. The old version is still running.
- **"Too many failed attempts":** wait 15 minutes. If a stranger is causing it, clear the failures from this Mac, then sign in straight away:

  ```bash
  railway ssh --service api -- python -m veytrix_api.unlock_login
  ```

  Run it in the folder that is linked to the Veytrix project. It prints how many failed attempts it removed. It does not change your login or end a session, and the limits stay on, so a stranger who keeps trying can lock it again. The first time, Railway asks to register an SSH key. This only works while the api service is running.

- **Lost phone or password:** run the script again and replace both values. Every session ends.
- **Suspected break-in:** remove the web domain first, then replace the login values and the keys.
- **Chat says the AI budget is used up:** the API process allows 6 Claude replies, then answers from stored records until it restarts. The worker has its own limit of 12 calls and $0.12 a day.
