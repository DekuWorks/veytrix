# Environment variables and boundaries

Phase 0 of `VEYTRIX_MASTER_CURSOR_TASKS.md` v1.0. Date: 9 November 2026.

The optional owner sign-in inventory was updated on 30 December 2026. The shell
snapshot below is historical; it does not describe the current Railway deployment.
See [owner sign-in setup](../owner-sign-in.md) for provider activation status.

No secret value was read or printed to write this file. Presence was checked with a shell test that reports only `SET` or `unset`. On this machine, in the shell used for the audit, every variable below was `unset`, and there is no `.env` file at the repository root or in `apps/web`. `tests/test_phase0_inventory.py` fails if code reads a variable this table does not list. The scan covers Python under `services/`, `apps/web/src`, `rpc_env_var` entries in YAML, Compose `${}` references, and Foundry `vm.env*` reads in `contracts/**/*.sol`. It skips `contracts/lib`, `contracts/out`, `contracts/cache`, and `contracts/broadcast`: the first is vendored third-party code that is gitignored, and the rest are build or run artefacts. None is Veytrix source.

## Inventory

Class: **config** is safe to share, **secret** must never be committed or logged, **gate** is a deliberate safety switch.

| Variable | Read by | Class | Default or expected value | Notes |
| --- | --- | --- | --- | --- |
| `VEYTRIX_ENV` | API settings, Alembic, `infra/docker/api-entrypoint.sh` | gate | `local` | `local` or `hosted`. Any other value refuses boot. `hosted` also needs a Railway private database, and the API needs the owner login (ADR 0003). This is the process gate, not the runtime mode. |
| `VEYTRIX_OWNER_PASSWORD_HASH` | API settings, hosted only | secret | unset | scrypt hash from `scripts/create_owner_login.py`. Missing or weak refuses a hosted boot. |
| `VEYTRIX_OWNER_TOTP_SECRET` | API settings, hosted only | secret | unset | Authenticator key from the same script. Changing either value ends every session. |
| `VEYTRIX_PUBLIC_ORIGIN` | API settings, hosted only | config | unset | The exact `https://` address of the site. A write from any other origin is refused. |
| `VEYTRIX_TRUSTED_PROXY` | API settings, hosted only | config | unset | Host or address of the web service. The API trusts `X-Real-IP` only from that peer. Missing refuses a hosted boot. |
| `VEYTRIX_GOOGLE_CLIENT_ID` | API settings, `veytrix_api/oidc.py` | config | unset | Hosted Google OAuth web client ID; optional provider stays hidden until its credentials and owner allowlist are complete. |
| `VEYTRIX_GOOGLE_CLIENT_SECRET` | API settings, `veytrix_api/oidc.py` | secret | unset | Matching Google client secret. Server only; never a browser variable. |
| `VEYTRIX_GOOGLE_OWNER_EMAIL` | API settings, `veytrix_api/oidc.py` | secret | unset | Exact approved owner email. Requires a validated ID token with boolean `email_verified=true`; no alias or domain fallback. |
| `VEYTRIX_GOOGLE_OWNER_SUBJECT` | API settings, `veytrix_api/oidc.py` | secret | unset | Exact Google subject. At least email or subject is required; when both are set, both must match. |
| `VEYTRIX_APPLE_CLIENT_ID` | API settings, `veytrix_api/oidc.py`; local provisioning command | config | unset | Apple Services ID. Normal and setup return URLs must belong to this same Services ID. |
| `VEYTRIX_APPLE_CLIENT_SECRET` | API settings, `veytrix_api/oidc.py`; local provisioning command | secret | unset | Apple client-secret JWT. Track its expiry; the signing private key is not needed by the API runtime. |
| `VEYTRIX_APPLE_OWNER_SUBJECT` | API settings, `veytrix_api/oidc.py` | secret | unset | Exact owner subject obtained by authenticated local provisioning. No email fallback or public enrollment. |
| `TWILIO_ACCOUNT_SID` | API settings, `veytrix_api/phone_login.py` | config | unset | API-only account identifier. A complete Verify configuration is required before the phone option appears. |
| `TWILIO_AUTH_TOKEN` | API settings, `veytrix_api/phone_login.py` | secret | unset | Verify authentication token; no automatic retries or arbitrary recipients. |
| `TWILIO_VERIFY_SERVICE_SID` | API settings, `veytrix_api/phone_login.py` | config | unset | Verify service identifier; configure SMS and six-digit codes. |
| `VEYTRIX_OWNER_PHONE_E164` | API settings, `veytrix_api/phone_login.py` | secret | unset | Saved owner destination only. Never returned to the browser or accepted as a login request field. |
| `VEYTRIX_MODE` | API settings | config | `development` | `development`, `paper`, or `live`. Default `development`. `live` refuses boot. Development does not need Claude, Supabase, or Alpaca. |
| `VEYTRIX_ENABLE_LIVE_BROKER` | API settings | gate | unset or `0` | Truthy refuses boot. Never set it. |
| `VEYTRIX_PAPER_DESKS_ENABLED` | API and research worker | config | `0` | Set to `1` on both hosted services to run recurring desk jobs and the independent simulated account. This does not enable a brokerage or real-money execution. |
| `ANTHROPIC_API_KEY` | `veytrix_api/providers.py` (presence only) | secret | unset | The API checks that a non-empty value exists and does not log or return it. Unset means the mock path. A set value is still not a connection. No request is sent. |
| `DATABASE_URL` | API settings, MAC-01 CLI, swapbot (via API settings) | secret | `postgresql+psycopg://veytrix:local-dev-only@127.0.0.1:5432/veytrix` | Host must be `127.0.0.1`, `localhost`, or `postgres`, or in hosted mode end in `.railway.internal`. A host override in the query string is refused. On this machine the Veytrix database is port 5433; 5432 is `daypilot-db`. |
| `VEYTRIX_RATE_LIMIT_PER_MINUTE` | API settings | config | loopback default | Process-local limiter. |
| `VEYTRIX_LOG_LEVEL` | API settings | config | `INFO` | |
| `VEYTRIX_SEC_CONTACT` | Research worker | config | unset | A contact email that SEC EDGAR asks each client to send. Unset means no filing is requested. |
| `ANTHROPIC_MODEL` | `veytrix_api/claude_provider.py` | config | built-in default | Overrides the Claude model name. |
| `VEYTRIX_PAID_INFERENCE` | API settings | gate | unset | Allows the inference router to choose a paid provider. Off by default. |
| `VEYTRIX_AI_MONTHLY_CEILING_USD` | API settings | config | `0` | Router ceiling. Zero keeps paid inference off. |
| `VEYTRIX_OLLAMA_URL` | API settings | config | unset | Optional local model address. |
| `VEYTRIX_FLAG_AGENT_CHAT` | API settings | config | on | Direct chat. |
| `VEYTRIX_FLAG_GROUP_CHAT` | API settings | config | on | Group chat. |
| `VEYTRIX_FLAG_AUTONOMOUS_DISCUSSIONS` | API settings | config | off | Desk-to-desk discussions. |
| `VEYTRIX_FLAG_VOICE_CHAT` | API settings | config | off | Voice chat. |
| `VEYTRIX_COMMS_MESSAGES_PER_MINUTE` | API settings | config | `30` | Process-local chat limit. |
| `VEYTRIX_REALTIME_URL` | API settings | config | unset | Realtime doorbell address. Unset means polling. |
| `VEYTRIX_REALTIME_SERVER_KEY` | API settings | secret | unset | Server key for the doorbell. Never sent to the browser. |
| `MAC01_LIVE_CONFIRM` | MAC-01 config; `services/api/veytrix_api/submission.py` (compare only) | gate | unset | `I_UNDERSTAND_REAL_MONEY` is one of eight live conditions. The API only compares it and never returns it. |
| `ALPACA_PAPER_API_KEY` | MAC-01 config; worker, through `veytrix_market/equity_bars.py` | secret | unset | MAC-01 orders and read-only daily bars. The worker sends it only to `data.alpaca.markets`. The pair once pasted in chat is compromised and must be regenerated. |
| `ALPACA_PAPER_SECRET_KEY` | MAC-01 config | secret | unset | As above. |
| `ALPACA_LIVE_API_KEY` | MAC-01 config | secret | unset | Live. Keep separate from paper. Not needed for anything in Phase 0. |
| `ALPACA_LIVE_SECRET_KEY` | MAC-01 config | secret | unset | As above. |
| `SOLANA_DEVNET_RPC_URL` | `services/ai-research/swapbot.yaml` (`rpc_env_var`) | secret | unset | Testnet RPC. Provider URLs often embed an API key. |
| `ETHEREUM_SEPOLIA_RPC_URL` | `swapbot.yaml` | secret | unset | As above. |
| `BASE_SEPOLIA_RPC_URL` | `swapbot.yaml` | secret | unset | As above. |
| `VITE_API_BASE_URL` | `apps/web/src/api/client.ts`, `infra/docker/web.Dockerfile` | config | `http://127.0.0.1:8000` | Bundled into the browser. Empty in the hosted image, which means "this site" and turns the login page on. |
| `BASE_URL` | `apps/web/src/main.tsx` | config | `/` | Set by Vite from its `base` option, not by you. |
| `VITE_SUPABASE_URL` | `apps/web/src/pages/SanctumPage.tsx` | config | unset | Bundled into the browser. No Veytrix Supabase project exists. |
| `VITE_SUPABASE_ANON_KEY` | `SanctumPage.tsx` | config | unset | Public anon key only. `realtime.ts` refuses a service-role key. |
| `POSTGRES_PASSWORD` | `docker-compose.yml` | secret | `local-dev-only` | Placeholder for loopback Compose only. |
| `SWAPBOT_RPC_URL` | Comment in `contracts/script/Deploy.s.sol` | secret | unset | Foundry dry run only. Not run. Contracts are not deployed. |
| `SWAPBOT_PRIVATE_KEY` | `contracts/script/Deploy.s.sol` (`vm.envUint`; documented near line 14, read near line 43) | secret | unset | A testnet deployer key for the Foundry deploy script only. **This build does not deploy those contracts.** The paper-swap CLI accepts no private key and refuses to run if any variable ending in `PRIVATE_KEY` holds a value (`veytrix_ai/guards.py`, `tests/test_swapbot.py::test_private_key_is_refused_and_not_echoed`), and that includes this one. Never set it in a shell that runs the CLI. No value belongs in this repository or in a doc. |
| `SWAPBOT_VARIANT` | `contracts/script/Deploy.s.sol` (`vm.envOr`) | config | `swaprouter02` | Picks the helper variant for the deploy script. Any other value than `swaprouter02` or `swaprouter` reverts, and `swaprouter` is also refused on Sepolia. Not run in this build. |
| `SEPOLIA_RPC_URL` | `contracts/test/Fork.t.sol` (`vm.envOr`), `contracts/README.md` | secret | unset, tests skip | RPC URL for a local Sepolia fork test. Nothing is broadcast. Provider URLs often embed an API key. |
| `MAINNET_RPC_URL` | `contracts/test/Fork.t.sol` (`vm.envOr`) | secret | unset, tests skip | RPC URL for a local mainnet fork test of the original router. Read-only fork, nothing is broadcast. Provider URLs often embed an API key. Not used by any Veytrix runtime. |
| `CI` | `tests/` | config | `true` in GitHub Actions | Lets the schema tests use port 5432 in CI only. |

The swapbot also refuses to start when any variable ending in `PRIVATE_KEY`, `MNEMONIC`, or `SEED_PHRASE` holds a value (`veytrix_ai/guards.py`). Those are refusal patterns, not inputs. `SWAPBOT_PRIVATE_KEY` above is one such name: it exists only for the unused Foundry script, and setting it makes the CLI refuse.

No key value is stored in the tree. The API does not read Alpaca keys. Optional
owner login now reads the Google, Apple, and Twilio values listed above; those
methods stay unavailable until their complete configuration is supplied. Also
absent: an OpenAI key, a WhatsApp token, a DayPilot credential, a TradingView
webhook secret, AWS credentials, and any bank or payment credential.

## Boundaries

| Environment | Exists? | How it is enforced today |
| --- | --- | --- |
| Local | Yes, on this machine | `VEYTRIX_ENV=local` boots only with a loopback database. Compose publishes on `127.0.0.1` only. |
| Paper | Partly | MAC-01 config defaults to `mode: paper`, `submit_orders: false`. No paper keys are configured, so no paper order can be sent. The API itself has no broker client. Swaps are simulated and testnet-only. |
| Staging | No | The API refuses any `VEYTRIX_ENV` other than `local` or `hosted`. Phase 1 lists a staging preview; it needs auth first. |
| Hosted | Prepared, not deployed | `VEYTRIX_ENV=hosted`, paper only. Needs the owner login and a Railway private database (ADR 0003, `docs/hosting.md`). |
| Production | No | Any other environment name is refused. |
| Live (real money) | Code path exists, unused | MAC-01 CLI only, behind eight conditions in `services/quant/README.md`, $100 caps, and the kill switch. Not enabled and not reviewed (`docs/reviews/PENDING.md` item 11). |

## Rules for later phases

- A new secret goes in this table with its class before code reads it.
- No secret in a `VITE_` variable. Anything with that prefix is shipped to the browser. The inventory test rejects `VITE_` names containing `SECRET`, `SERVICE_ROLE`, `PRIVATE`, or `PASSWORD`.
- Paper and live broker keys stay in separate variables. The API process must never read either. The worker reads only the paper pair, for prices.
