# Continuous paper operations

Veytrix has three distinct records of activity:

1. The always-on research worker runs ten desk roles and an **internal simulated account**.
2. The separate MAC-01 paper service can submit bounded **Alpaca paper orders** when its own credentials are configured and verified.
3. Owner conversations can use Claude when the configured API credential is accepted and the shared inference allowance is available.

The API never submits a broker order. A website login, a model credential, a public price feed, and a broker account connection have separate health states. A successful request through the ChatGPT Alpaca connector does not provision credentials in Railway.

## Roles and schedules

| Desk | Scheduled work | Inputs / limitations |
| --- | --- | --- |
| Roads | Coordinate the floor; review role status, failures and source availability | Durable job results and source timestamps |
| Dayvid | Intraday setup review | Completed BTC/USD five-minute candles; shares Nyx's scan and does not duplicate its position |
| Nyx | Crypto scans and eligible internal paper positions | BTC/USD, ETH/USD, SOL/USD; public Alpaca crypto bars |
| Vex | Stock setup analysis and eligible internal paper positions | AAPL daily IEX bars; paper API credentials required |
| Lyra | ETF setup analysis and eligible internal paper positions | SPY daily IEX bars; paper API credentials required; this is not yet a target-weight rebalance strategy |
| Astra | Review stored SEC filing metadata and source freshness | Metadata and links, not a claim that filing documents were read |
| Aegis | Check cash, exposure, drawdown, freshness and ledger reconciliation | Deterministic internal paper controls, including entry vetoes |
| Midas | Reconcile internal cash, costs, positions and P&L | No transfers, withdrawals or profit payouts |
| Cipher | Review available paper-swap records and readiness | Missing live protocol/pool data is an explicit blocker; no invented APY |
| Futures | Report futures/FX data readiness | No working futures or forex feed is configured in this release |

Market, coordinator, risk and treasury jobs run every 60 seconds. Research, DeFi and Futures reviews run every 15 minutes. SEC metadata ingestion retains its six-hour cadence. Jobs persist their next-run time, result and evidence. An idle job waiting for its next run is not the same as a stopped worker.

The scheduler takes a Postgres transaction advisory lock. Book evaluation, role results and presence updates commit together; a failed book evaluation rolls back its partial changes and records a failure. Replaying a time bucket does not create duplicate work. Registry pause/disable states block new entries for the affected desk. The operations endpoint uses a read-only repeatable-read transaction so one response cannot combine cash from before a worker commit with fills from after it.

## Internal account and forward simulation

The independent virtual account starts with **USD 10,000**. It does not import or alter existing Alpaca positions, and the old manually saved portfolio sizing plans remain separate.

| Rule | Default |
| --- | --- |
| Planned risk per new position, including estimated costs | 0.5% of current virtual equity |
| Maximum position allocation | 10% of virtual equity |
| Maximum total open allocation | 30% of virtual equity |
| Daily loss limit for new entries | 1% |
| Weekly loss limit for new entries | 3% |
| Fee assumption | 10 basis points each side |
| Slippage assumption | 5 basis points against the position each side |
| Leverage / shorts | None |
| Position duplication | One open position per instrument across desks |

Daily and weekly loss limits latch after they are reached. Their periods use UTC dates, with the week's baseline starting Monday; a new period uses the first available observed equity. A pause stops new simulated entries. Protective stop/target processing continues for existing internal positions. Stale or missing marks and a failed cash reconciliation also stop new entries.

Cash movements and realized P&L use the same eight-decimal notional convention. Each exit includes both entry and exit fees in net realized P&L. The account reconciles against all fills, even though the UI displays only the latest 100. Audit events and trade records are append-only in Postgres.

### Experimental strategy: SR-CANDLE-01

This new research rule is separate from MAC-01. It uses 52 completed candles: 50 context candles, then a bullish rejection candle and a later confirmation candle. Support and resistance come from the preceding 20-bar window. SMA20/50 classify trend; further tests constrain stop distance, support proximity and resistance room. The candidate's planned target is 2R before the simulator's actual costs and later execution price.

An eligible observation is stored first. It can produce an internal fill only on a later completed bar's close, with the fee and slippage assumptions applied. The engine rechecks cash, exposure, registry state, pause, freshness and reward after costs. It does not fill historical signals at first boot. The final planned reward after costs must be at least 1.5 times the estimated risk.

Stop and target checks begin on bars after the simulated entry. If a completed candle touches both, the stop is applied first because the intrabar order is unknown. A gap below a stop uses the worse opening price plus adverse slippage. If any interval of held crypto-position history is missing, the book withholds valuation and further entries rather than inventing the missing exit. A provider response that moves backward cannot rewind the position cursor or recreate an older setup; its valuation becomes unavailable until current data resumes.

For held daily positions, the returned window must include the last processed candle before any later exit is evaluated. This blocks processing across a missing history boundary without treating weekends and market holidays as missing candles.

These are explicit bar-based simulation assumptions. They do not model an order book, queue priority, exchange outages, every fee, dividends, or real liquidity. Passing software tests does not establish that the strategy is profitable.

### Sources and freshness

Public crypto uses `alpaca-crypto-us`; it makes read-only requests without credentials. The worker rejects unfinished, invalid, duplicated, gapped or stale crypto candles. Five-minute data becomes unavailable after a 15-minute freshness threshold. Keyed AAPL/SPY data is IEX-only and daily, not consolidated intraday market data. Daily bars are accepted only after conservative completion and have a five-day freshness limit to accommodate market closures; the UI retains the actual source timestamp.

Coinbase remains the existing personal display source. It is not used to value or execute the new internal book. See [the data-source review](licenses/DATA_SOURCES.md) for source scope and account-specific questions.

## API and owner controls

- `GET /api/v1/paper/operations` returns worker health, ten schedules, recorded events, analyses, the internal account, open simulated positions and recent fills.
- `POST /api/v1/paper/control` accepts only `{ "paused": true|false }`. It does not place an order or change a brokerage mode.
- Existing owner authentication and same-origin checks cover both routes. No route was added to `OPEN_ROUTES`.
- Sanctum Activity shows actual work events. Conversations remain available separately.
- Portfolio shows the internal book separately from manual sizing plans and any broker account.

## Claude verification

`GET /api/v1/inference/language` reads durable provider evidence without making a paid request. A Claude success is associated with the current credential fingerprint and remains current for 15 minutes; a later failure takes precedence. The response includes the last successful/attempted timestamps, a safe error class, and the remaining estimated allowance. A configured key alone is not a verified connection.

`POST /api/v1/inference/language/probe` performs a fixed owner-authorized connectivity request, with a 60-second database cooldown. All actual speak, chat and probe requests share the existing estimated USD 0.05 rolling 24-hour allowance, reserving USD 0.01 before each request. Failed requests retain their reservation; restarting a process or changing a key cannot reset it. This is an estimated request guard, not an Anthropic invoice. No prompt, completion text, API secret or raw provider error body is kept in the verification ledger.

## Separate Alpaca paper runner

The image supports this private service start command:

```text
python -m veytrix_quant.mac01.paper_service
```

Its default `config/mac-01-paper-hosted.yaml` limits the existing MAC-01 strategy to AAPL, daily SMA20/50, IEX data, paper mode, USD 100 per trade/position, at most two orders per day, and a USD 20 daily-loss cutoff. It refuses live-mode configuration and live credentials before constructing a client. `--dry-run` disables submission; `--once` performs one check and exits.

It verifies the paper account every 60 seconds, runs the strategy once at startup, then at five minutes after each official market session open (normally 09:35 America/New_York). The existing engine still checks its execution window and deterministic crossover rule. Restarting reuses the existing ledger and order identities. The runner only manages AAPL; it does not touch an existing NVDA position or import broker balances into the internal account.

The shared owner pause, MAC-01 pause and kill switch are checked before strategy work and again immediately before submission. Missing or busy control rows block submission. Missing credentials produce `not_configured` while the process remains alive. A rejected credential produces `disconnected` and a sanitized error code. The dashboard requires an unblocked ACTIVE paper account checked within 120 seconds before displaying the broker as connected.

The shared pause stops **all MAC-01 submissions, including crossover sells**. Continued protective stop/target processing under pause applies only to the internal simulated account. MAC-01 is a separate crossover strategy and does not acquire the internal account's stop/target rules or percentage-based risk limits.

Deploy this service only when its credentials can be configured and verified. Use the existing Python image/build context, one replica, private networking only, `DATABASE_URL=${{postgres.DATABASE_URL}}`, and the hosted paper flags. Reference the paper credentials from the worker (`${{worker.ALPACA_PAPER_API_KEY}}` and `${{worker.ALPACA_PAPER_SECRET_KEY}}`) so a key replacement has one source. It does not need Claude or owner login secrets.

## Railway rollout and recovery

Required on API and worker:

```text
VEYTRIX_ENV=hosted
VEYTRIX_MODE=paper
VEYTRIX_ENABLE_LIVE_BROKER=0
VEYTRIX_PAPER_DESKS_ENABLED=1
```

Provider credentials belong in Railway variables, never Git:

```text
worker/ALPACA_PAPER_API_KEY
worker/ALPACA_PAPER_SECRET_KEY
worker/ANTHROPIC_API_KEY
api/ANTHROPIC_API_KEY
```

Keep the existing owner authentication variables and SEC contact value. Credential presence alone is not a successful provider check. A 401 means the provider rejected the saved credential; rotating a key requires updating all services that use it.

The API may reference `${{worker.ANTHROPIC_API_KEY}}` so both processes use the same provider credential without duplicating the value in source control. Redeploy both consumers after replacing a referenced credential. Never add provider secrets to frontend variables, application source, test fixtures, logs, or Git history.

### Owner communication check before paper submission

For the owner's activation request, keep `/paper/control` paused while connecting providers. A paper runner can be started with `--dry-run` to verify account health without allowing submissions. Adding a key is not permission to skip this check.

1. Confirm authenticated owner access, current worker activity, and the remaining shared inference allowance.
2. Open the Roads direct conversation and send `What are you working on?` through the same streaming endpoint used by Sanctum. Require a persisted `model_generated` response with Anthropic provider evidence; HTTP 200 or streamed chunks alone are insufficient.
3. Repeat the same request with the same `client_message_id` to confirm it returns the original messages without another provider attempt.
4. Ask Roads `Have Astra research <subject>`, using a subject already present in the stored research records. Verify Astra's and Aegis's tasks finish with stored evidence, and Roads records a summary citing those messages. At least one worker-generated reply must have actual provider evidence to verify the worker credential separately from the API.
5. Re-read the conversation after a new owner session, then verify the current paper account, data access, reconciliation, pause controls, and daemon readiness.
6. Only after the requested checks pass, enable the reviewed paper runner and resume the shared pause. A valid strategy signal is still required; do not place an arbitrary order merely to show activity.

This sequence normally uses three model attempts. Check the remaining allowance first, avoid a separate paid probe when the actual chat can establish connectivity, and do not reset the budget ledger to force a pass. The inference verification window can expire while an idle provider remains usable; the UI reports evidence age rather than inventing a fresh connection.

The API's existing pre-deploy command applies migration `0018_paper_operations`. Do not migrate the hosted database manually. The worker retries when it reaches a table before the deployment's migration completes. Only the web service is public.

Rollback can disable the new paper desk flag on API/worker and redeploy the prior application revision. Preserve the added ledger tables and history. Do not reset the virtual account, delete audit rows, rotate working login credentials, or replace existing paper positions as a routine deployment fix.

## Acceptance evidence

Before calling a rollout operational, verify all of the following on that deployed revision:

- API/web health and authenticated access still work.
- Ten scheduled role rows and fresh worker heartbeats exist.
- A new work result is persisted after the browser is closed and the schedule advances.
- Source timestamps, unsupported providers and rejected credentials are reported accurately.
- Account cash and fill history reconcile; a replay does not add duplicate work or fills.
- New entry pause/resume works; unavailable P&L is not rendered as zero.
- The narrow mobile and keyboard flows are usable, and production Railway verifiers pass.

Local tests and source probes are implementation evidence. They are not proof that the corresponding Railway deployment is already live.
