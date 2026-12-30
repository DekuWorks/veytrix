# Optional owner sign-in methods

The hosted desk always keeps its password and six-digit authenticator login.
Google, Apple, and phone sign-in can replace the password step after their
configuration is complete. **Every method still requires the existing Veytrix
authenticator before a session is issued.** There is no public registration,
account discovery, password reset, or caller-selected phone recipient.

A deployed build does not activate a provider by itself. The login page asks the
API which methods have complete configuration and shows only those methods.
Unset, partial, or invalid configuration leaves that method unavailable and
keeps password sign-in usable. No real provider credentials or owner identifiers
belong in source, tests, screenshots, or logs.

**Activation status at the 2026-12-30 implementation review:** the current
Railway deployment does not have Google OAuth, Apple Sign in, or Twilio Verify
credentials configured. These optional methods are not active. Owner approval of
an email or phone number is not a substitute for the provider credentials.

## Google

Create a Google OAuth client for a **Web application**. Register this exact
redirect URI, substituting the configured public origin without a trailing slash:

```
<VEYTRIX_PUBLIC_ORIGIN>/auth/callback/google
```

The browser never redirects to a separate public API hostname. Configure these
values only on the Railway **api** service:

| Variable | Required value |
| --- | --- |
| `VEYTRIX_GOOGLE_CLIENT_ID` | The web application's OAuth client ID |
| `VEYTRIX_GOOGLE_CLIENT_SECRET` | The matching secret, sealed |
| `VEYTRIX_GOOGLE_OWNER_EMAIL` | The exact owner-approved Google email |
| `VEYTRIX_GOOGLE_OWNER_SUBJECT` | Optional exact Google `sub`; if supplied with email, both must match |

At least an exact email or an exact subject must be supplied. An email match
requires the verified ID token's `email_verified` claim to be the boolean `true`.
Comparison is case insensitive; the application does not collapse dots, strip
plus aliases, accept another domain, or fall back to any signed-in Google user.
Google uses the authorization-code flow with S256 PKCE, state, and nonce.
Consent scope is only `openid email`. Add the approved owner to the OAuth consent
screen's test users while the Google application is in testing status.

## Apple

This implementation uses Apple's **code-only, query-mode, no-scope** flow.
Apple requires `form_post` when name or email is requested. A provider POST would
conflict with this application's same-origin write rule, so name/email are not
requested and that rule stays unchanged.

In the Apple Developer account, enable Sign in with Apple for the primary App ID,
configure a Services ID for the website, and register the website domain and this
exact return URL:

```
<VEYTRIX_PUBLIC_ORIGIN>/auth/callback/apple
```

| API variable | Required value |
| --- | --- |
| `VEYTRIX_APPLE_CLIENT_ID` | The registered Services ID |
| `VEYTRIX_APPLE_CLIENT_SECRET` | Apple's client-secret JWT, sealed; generated for this Services ID using the developer Team ID, Key ID and Sign in with Apple private key |
| `VEYTRIX_APPLE_OWNER_SUBJECT` | The owner's exact Apple `sub` for this application/team |

Apple remains disabled until all three exist. **Subject provisioning awaits an
interactive Apple login by the owner.** It cannot be inferred from the approved
email, the Apple developer Team ID, or another application's identity.

The included local provisioning command binds that Apple login to the existing
Veytrix owner. It does not open a public enrollment API. The sequence is:

1. Register both `<VEYTRIX_PUBLIC_ORIGIN>/auth/callback/apple` and
   `<VEYTRIX_PUBLIC_ORIGIN>/auth/setup/apple` for the **same Veytrix Services ID**.
   Create its matching client-secret JWT. Leave `VEYTRIX_APPLE_OWNER_SUBJECT`
   unset while provisioning, so normal Apple sign-in remains disabled.
2. In a private, interactive local terminal, provide `VEYTRIX_PUBLIC_ORIGIN`,
   `VEYTRIX_APPLE_CLIENT_ID`, and `VEYTRIX_APPLE_CLIENT_SECRET` through your secure
   local environment. Do not put the secret in a command argument or shell history.
   With the repository's Python dependencies installed, run:

   ```bash
   .venv/bin/python scripts/provision_apple_owner.py
   ```

3. Enter the existing Veytrix owner password and a current authenticator code at
   the hidden prompts. The command must authenticate to Veytrix before continuing.
   Open its Apple authorization URL and sign in to the Apple account you intend
   to allow. Complete the return within five minutes.
4. The script-free setup page asks you to copy its full address-bar URL, including
   the one-use code and state. Paste that URL at the command's hidden
   prompt. Authlib exchanges the code and validates Apple's signature, issuer,
   the same Services ID audience, expiry, and the saved nonce/state. The command
   rechecks the existing owner session before emitting only the validated `sub`
   on stdout; it then attempts to end that temporary Veytrix session.
5. Place that exact `sub` in the sealed API environment variable, then test normal
   Apple login plus Veytrix TOTP. Close the setup tab, remove its history entry,
   and clear the setup URL from the clipboard afterward.

Provider tokens are neither printed nor written to disk. Unlike the normal SPA
callbacks, this script-free setup page does not erase its address-bar URL or
browser history automatically. That URL contains a one-use authorization code,
so do not share it or record the terminal/browser
session. Apple stays disabled until the owner completes this setup and the
verified subject is configured. Do not temporarily allow every Apple subject,
borrow another application's identity, or upload a token to an inspection site.

**A Google email is not an Apple subject.** An Apple private-relay
email, a claimed email, or a subject copied from an unverified token cannot enroll
an owner.

Generate and rotate the client-secret JWT with maintained JOSE tooling following
Apple's instructions; do not hand-build a signature. Keep the `.p8` signing key
outside this repository. This app accepts the resulting secret JWT and does not
need the signing key in its runtime. Track the JWT's expiry and replace it before
it expires. An expired client secret fails closed and does not affect password
sign-in. Apple's current discovery metadata does not advertise PKCE; this build
uses the confidential client, nonce, one-use state and exact subject allowlist,
and does not claim PKCE support for Apple.

## Phone with Twilio Verify

Create a Twilio Verify service with **SMS enabled and code length set to six
digits**. This is the UI/API contract; other Verify code lengths are not enabled
by this build. Set these API-only values:

| Variable | Required value |
| --- | --- |
| `TWILIO_ACCOUNT_SID` | The Twilio account SID beginning `AC` |
| `TWILIO_AUTH_TOKEN` | The matching authentication token, sealed |
| `TWILIO_VERIFY_SERVICE_SID` | The Verify service SID beginning `VA` |
| `VEYTRIX_OWNER_PHONE_E164` | The owner-approved number in E.164 form, sealed |

The saved number is never returned to the browser or accepted as a request field.
The browser can only request a code to that saved destination. A trial Twilio
account requires the recipient to be verified with Twilio before it can receive
a message. Complete the provider's account, sender, geographic, and billing setup
before enabling the method. These external account steps are not performed by
installing this code.

Postgres reserves each send **before** contacting Twilio: one send per 60 seconds,
at most five per hour, and ten per rolling 24 hours across all browsers. Failed
or ambiguous sends still consume the reservation. There are no automatic send
retries. Each browser-bound challenge lasts five minutes and allows at most five
code checks. Twilio must return `approved` with the exact expected account,
service, destination, channel, and verification SID. Approval rotates the browser
proof and advances only to the Veytrix authenticator step. The SMS code alone can
never open the desk.

## Boundaries and storage

All login actions remain on **POST `/api/v1/auth/login`**. `OPEN_ROUTES` is
unchanged: only that POST and GET `/api/v1/health` are public. The same Origin check
applies to password, provider start/callback, SMS start/check, and authenticator
completion. The normal Google/Apple SPA callbacks remove their query string, then
POST code and state from the site's origin. There is no API callback exception
for an external Origin, no OAuth token in local/session storage, and no new API
hostname.

Authlib 1.10 validates provider signatures and ID-token issuer, audience, expiry,
nonce, and subject using provider metadata and signing keys. HTTPX2 supplies the
async transport. Requests have bounded timeouts and do not follow redirects.
The Google PKCE verifier stays server-side. Authorization state is consumed
before token exchange; a successful provider response rotates the transient
cookie, and authenticator completion consumes the proof while recording the
existing global TOTP replay check and issuing a new random session.

The transient cookie is `__Host-veytrix_sso`: Secure, HttpOnly, SameSite=Lax,
Path=/, no Domain, with a five-minute lifetime. The final session retains the
existing Secure/HttpOnly/SameSite=Strict policy. Changing owner credentials or a
provider's owner policy invalidates previous sessions and pending proofs.

Migration `0017_google_sso` adds `private.owner_sso_challenges` and
`private.owner_sms_sends`. Both enforce row-level security with policies for
`CURRENT_USER`. Pending state expires after five minutes; send reservations are
retained for the rolling 24-hour cap. Provider access/refresh/ID tokens and raw
cookie values are not stored. Callback access logging is disabled and its HTML
uses `Cache-Control: no-store` in nginx;
Authlib's verifier-bearing DEBUG messages are disabled. Auth validation failures
return a generic message without echoing any input.

Railway's normal API pre-deploy step applies the migration. Do not run the
migration manually against the hosted database. Deploy the API before its web
client so the additional login intents exist before the UI can use them. The
worker needs no login-provider secrets.

## Verification before activation

The automated tests use real scratch Postgres, signed test ID tokens validated by
Authlib, mocked provider HTTP, and mocked SMS delivery. They cover existing
password login, invalid/replayed/expired state, disallowed owners, invalid ID-token
claims, provider outages, Origin enforcement, browser-cookie rotation, TOTP,
durable SMS quotas, and bounded verification attempts. They never send real SMS.
The frontend checks callback URL removal and one exchange under React Strict
Mode, configured-only buttons, and separate SMS/authenticator steps.

After real provider credentials are installed, verify the configured owner's
complete login in a fresh browser, reject another provider account, confirm the
authenticator step, and confirm password sign-in still works. Until that live
provider test completes, describe the implementation as available for setup,
not as an activated provider login.

## Primary references

- [Authlib Starlette integration](https://docs.authlib.org/en/stable/oauth2/client/web/starlette.html)
- [Authlib web clients and PKCE](https://docs.authlib.org/en/stable/oauth2/client/web/index.html)
- [Authlib 1.10.0 release](https://github.com/authlib/authlib/releases/tag/v1.10.0)
- [HTTPX2 source and changelog](https://github.com/pydantic/httpx2/blob/main/src/httpx2/CHANGELOG.md)
- [Google OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect)
- [Apple authorization request](https://developer.apple.com/documentation/signinwithapplerestapi/request-an-authorization-to-the-sign-in-with-apple-server.)
- [Apple provider metadata](https://appleid.apple.com/.well-known/openid-configuration)
- [Apple token validation](https://developer.apple.com/documentation/signinwithapplerestapi/generate-and-validate-tokens)
- [Twilio Verify service](https://www.twilio.com/docs/verify/api/service)
- [Twilio verification check](https://www.twilio.com/docs/verify/api/verification-check)
- [Twilio rate limits and timeouts](https://www.twilio.com/docs/verify/api/rate-limits-and-timeouts)
