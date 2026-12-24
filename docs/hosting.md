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

Run this in your own terminal. It asks for a password, sets up your authenticator app, and puts each value on the clipboard for you to paste. It prints no secret.

```bash
.venv/bin/python scripts/create_owner_login.py
```

| Service        | Variable                      | Value                                                   |
| -------------- | ----------------------------- | ------------------------------------------------------- |
| api            | `VEYTRIX_OWNER_PASSWORD_HASH` | From the script                                         |
| api            | `VEYTRIX_OWNER_TOTP_SECRET`   | From the script                                         |
| api and worker | `ANTHROPIC_API_KEY`           | Your Anthropic key                                      |
| worker         | `ALPACA_PAPER_API_KEY`        | New paper key                                           |
| worker         | `ALPACA_PAPER_SECRET_KEY`     | New paper secret                                        |
| worker         | `VEYTRIX_SEC_CONTACT`         | An email address. The SEC asks each client to send one. |

Mark each one as sealed, then deploy. Until the login values and the web domain exist, the API refuses to start. That is deliberate.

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
- **Lost phone or password:** run the script again and replace both values. Every session ends.
- **Suspected break-in:** remove the web domain first, then replace the login values and the keys.
- **Chat says the AI budget is used up:** the API process allows 6 Claude replies, then answers from stored records until it restarts. The worker has its own limit of 12 calls and $0.12 a day.
