# ADR 0003: Private hosting on Railway

## Status

Accepted 23 December 2026. Supersedes the local-only hosting decision in ADR 0002. Every trading limit in ADR 0001 and ADR 0002 still holds. Not deployed yet.

## Context

The desks stop when the owner's Mac stops, so the 30-day paper record cannot start. The owner wants to use Veytrix from a phone, with nobody else able to open it. The API had no login, so it refused every non-local environment.

## Decision

- Railway runs four services: web (nginx), API, worker, and Postgres. Only web has a public URL. It passes `/api` to the API over the private network.
- `VEYTRIX_ENV` gains one value, `hosted`. It boots only with a database on `.railway.internal` and with no live Alpaca variable set. The API also needs a complete login. The worker accepts no requests, so it does not receive the login secrets.
- There is one owner, with a password and an authenticator code. There is no sign-up, no reset page, and no accounts table.
- Every path is private unless it is in `OPEN_ROUTES`, which holds the health check and the login.
- Sessions are database rows, so signing out works at once and a restart does not sign the owner out.
- A write must carry the exact site origin.
- The API's pre-deploy command updates the database tables before each new version starts. The owner approved automatic updates on 23 December 2026.
- Paper only. `VEYTRIX_ENABLE_LIVE_BROKER`, `VEYTRIX_MODE=live`, and the live authorisation constant refuse boot in both environments.

## Consequences

Good:

- The desks and the paper record no longer depend on one machine.
- A route added later is private without extra work.

Bad:

- There is now a public address to attack, and a monthly bill.
- Railway can technically read the paper keys, the Anthropic key, and the database.
- Someone who fails to sign in 30 times in 15 minutes can stop the owner signing in for a while. Existing sessions keep working, and a command inside the API container clears the failures.
- A lost phone means making new login values on the Mac.
- A merged migration changes the hosted database without another prompt. A failed one stops the deploy, but a wrong one that succeeds needs a backup restore.

## Alternatives considered

- Supabase Auth or another login service: more features than one person needs, and another company holding access.
- A private network such as Tailscale instead of a login: strong, but it needs an app on every device. It could be added in front of this later.
- A signed cookie with no session table: simpler, but signing out could not end a stolen session.
- Railway's `railway.json` files: Railway has deprecated them, and existing ones stop working on 1 January 2027. `.railway/railway.ts` replaces them.
