# BTCPilot

BTCPilot is a multi-user BTC/NGN paper trading app. `backend/` contains the FastAPI API, framework-independent Python engine, database migrations, and backend tests. `frontend/` contains a separately built React, TypeScript, and Tailwind CSS dashboard.

## Configuration

Use a dedicated Neon database or branch and copy its **direct**, TLS-enabled PostgreSQL URL into `DATABASE_URL`. The app uses Psycopg and requires a direct Neon endpoint because it sets a PostgreSQL startup statement timeout. Set the environment variables in the shell or Vercel project settings. For local development, copy `backend/.env.example` to `backend/.env` and fill in the values privately. The API and migration command load that file by absolute path. Process variables take precedence, including those set in Vercel. Keep credentials out of source control.

| Project | Variable | Value |
|---|---|---|
| Backend | `DATABASE_URL` | Direct Neon connection URL with `sslmode=require` or stronger. |
| Backend | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google OAuth web client credentials. |
| Backend | `GOOGLE_REDIRECT_URI` | The frontend URL plus `/api/auth/callback`. Register that exact URI with Google. |
| Backend | `CRON_SECRET` | A random value of at least 32 characters. Vercel sends it as a Bearer token. |
| Frontend | `BTCPILOT_BACKEND_ORIGIN` | Public HTTPS origin of the backend Vercel project, with no path. |

From `backend/`, run `.venv\Scripts\python.exe -m app.store` with a migration-capable role and the intended `DATABASE_URL` when an environment is authorized for migration. It applies the existing migration to that database. Local PostgreSQL and Docker are unnecessary.

## Local development

From the repository root, run:

```powershell
Set-Location backend
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

To start the API from the repository root with the same settings, run `backend\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --no-access-log`. The migration command for an authorized environment is `backend\.venv\Scripts\python.exe -m backend.app.store` from that same root.

In `frontend/`, run `npm ci` and `npm run dev`. Open the Vite app at `http://localhost:5173`. Its development proxy forwards `/api` to FastAPI. The production frontend's `vercel.ts` rewrites the same routes to the configured backend so the browser uses first-party Google challenge and session cookies. Keep OAuth callback query strings out of access logs.

## Independent Vercel projects

- **Backend** sets the Vercel Root Directory to `backend/` and uses the FastAPI preset, `app/main.py` entry point, and `backend/vercel.json`. That configuration declares a Vercel **Schedules** POST every 15 minutes in UTC. Use the configured `CRON_SECRET`. Keep the scheduler endpoint on the backend origin.
- **Frontend** uses `frontend/` as the project root, the Vite preset, and `vercel.ts`. Set the backend origin before building. When running separate projects, register Google callbacks on the frontend origin used by the browser.
- Vercel Hobby Schedules is in beta with a 15-minute jitter window and a 5,000-run team cap per billing period. One quarter-hour schedule uses at most 2,976 scheduled runs in a 31-day month before manual or other project runs. The handler uses Vercel's `ce-vssscheduledat` header to identify the original quarter-hour. An invocation delivered 15 minutes late or more is skipped. Actual scheduling, protected preview settings, end-to-end cookie forwarding, and runtime are unverified until a controlled deployment. Hobby use is subject to Vercel's personal/non-commercial terms.

## Paper behavior

Sign in, authorize paper trading, set an allocation of at least ₦15,000, and turn on Buy and Sell independently. Each new account starts with ₦150,000 of simulated NGN. Orders execute on the backend, including after sign-out. The market tape is synthetic by default. Set `PAPER_FIXTURE` only for a locally accessible paper fixture file with `candles` (ascending arrays of UTC close epoch, high, low, close) and `quotes` (quarter-hour epoch string keys with timestamp, bid, ask and depths).

The detector uses 60 contiguous finalized one-minute candles, a 2% peak-to-trough dip, and a 0.5% recovery confirmed at a later close without a new low. Equal peaks use the most recent candle. A later peak rearms the detector. Each tenant can consume a recovery once. Missed periods can rebuild detector history, while stale events cannot submit a buy. Preserve immutable warm-up history in fixtures.

The simulator charges 0.1% in BTC on buys and 0.1% in NGN on sells. The default limit target rounds up to cover 2% expected net profit at the sellable BTC quantity. Overrides can realize a loss and expire with the holding. Reset reconciles paper orders, archives old position budgets, and leaves BTC in the simulated wallet. The real Quidax executor is disabled.

## Tests

From `backend/`, run `.venv\Scripts\python.exe -m unittest discover -s tests -v`. The three integration tests require `BTCPILOT_TEST_DATABASE` pointed at a **dedicated disposable direct Neon database**. They run migrations and truncate BTCPilot tables. Leave the variable unset to run the unit and API tests without a database. Run `npm test` and `npm run build` from `frontend/`.

The [original implementation contract](docs/BTCPilot_Codex_Handover.md) and [validation record](docs/Paper_Validation.md) are in the repository.
## Quidax Live mode

Live mode has a separate account row keyed to the authenticated BTCPilot user. The same
Quidax account can be connected to only one BTCPilot user at a time. Credentials are
encrypted using the existing tenant-bound vault. Paper balances, positions, and controls
remain independent.

- `QUIDAX_VAULT_KEY` is a private backend-only base64-encoded 32-byte key. Set it once
  and keep a secure backup. An empty key keeps the credential interface unavailable.
- `QUIDAX_LIVE_ENABLED` defaults to `false`. Only the exact value `true` enables
  Start Buy, Start Sell and exchange order submission. Connecting a key and saving a
  budget leave both controls off. Outstanding orders may still be checked when submission
  is disabled. Use Quidax credentials restricted to spot trading and balance reads.

### Rollout

1. Validate authenticated BTC/NGN wallet and market responses and order detail fixtures
   before any rollout. Verify that the chosen personal Quidax keys have trading and wallet
   access and cannot withdraw or transfer. A successful wallet read does not establish
   these permissions. BTCPilot books a fixed 0.1% BTC fee per live fill. Buy fees
   reduce BTC acquired, and sell orders reserve BTC for the fee in addition to the
   order quantity. Reported exchange fees are optional for reconciliation.
2. Use a disposable direct Neon branch for integration tests. For the intended deployment,
   apply the additive migration with the verified backend `DATABASE_URL` and migration
   role. From `C:\btcpilot\backend`, run
   `.venv\Scripts\python.exe -m app.store`. Migration `002_live_trading.sql` creates
   `pilot_live_accounts` and its scheduler index.
3. Configure `QUIDAX_VAULT_KEY` in the Vercel backend project and keep
   `QUIDAX_LIVE_ENABLED=false`. Deploy the backend, then the frontend. Verify the Live
   connection, balance refresh, wallet identity, allocation and disabled trading controls.
   Inspect the existing `paper-trading` Vercel Schedule and its execution history.
4. Enable `QUIDAX_LIVE_ENABLED=true` only after the provider contracts and a sanctioned
   sandbox or controlled rollout have been validated and explicitly authorized.
   Start Buy and Start Sell remain separate per-user authorizations.

### Public BTC/NGN candlestick chart

The landing page and both dashboards use the same chart and public read-only
`GET /api/chart/btcngn/{timeframe}` endpoint. The backend uses Quidax's public
ticker and candles. The 4h timeframe is aggregated from consecutive UTC-aligned
1h candles because the public 240-minute request returned no series. The chart
polls every 45 seconds while visible. A per-timeframe cache bounds upstream
requests and can show the last successful candle data as delayed during a brief
outage. The chart has no database, credentials, or scheduler dependencies.

### Market Intelligence

The existing quarter-hour job stores one read-only Quidax BTC/NGN snapshot after
trading processing. Both dashboard modes read that snapshot. Paper orders still use
the configured simulator or fixture. Progress and indicative P&L use the mode's
position accounting and the snapshot bid.

Apply backend migration `003_market_observation.sql` with the existing
`python -m app.store` command before releasing the backend. Configure the optional
backend-only `QUIDAX_MARKET_DATA_KEY` with a market-read credential for the recent-trade
cursor used by authenticated candle retrieval. Public one-minute candles can supply
finalized history when the authenticated feed is unavailable. Live orders use
Quidax's timestamped depth feed and recheck its age before submission. When depth
is unavailable, ticker bid and ask are displayed as reference prices. Without
contiguous finalized candles, the card marks signal evaluation unavailable.

### Exchange behavior and limitations

The adapter uses the Quidax Exchange API v1. It reads
`GET /users/me/wallets/{btc,ngn}`, `GET /markets/btcngn/order_book`,
`GET /trades/btcngn`, `GET /markets/btcngn/k_with_pending_trades/{trade_id}`,
`GET /users/me/orders/{order_id}`, and `GET /users/me/orders` with explicit BTC/NGN states.
It submits only price-bounded `POST /users/me/orders` limit orders. No transfer or withdrawal
endpoint is used.

The adapter uses the existing detector and the published BTC/NGN limits. Buy sizing
rounds down to an exchange lot after allowing for the modeled 0.1% fee within the
position's NGN cap. Buys credit gross filled BTC less the modeled BTC fee. Sell sizing
reserves the order quantity plus its BTC fee from both the managed position and the
available wallet balance. The default sell target divides 102% of the remaining cost
basis by the fee-adjusted, lot-rounded order quantity. Realized P&L deducts the cost
basis of both the BTC sold and the BTC used for the modeled fee. Holding-specific
target overrides still apply, including explicit below-cost targets. A buy can book
wallet changes before terminal status when its linked order's executed BTC volume
and average price corroborate both wallet changes. Other BTCPilot orders wait while
a buy is pending to keep its wallet evidence attributable.

The pre-order wallet snapshot and internal intent are committed before submission. Later
ticks reconcile known orders by exchange ID and deduplicate by trade ID. Quidax's published
create schema has no client order reference to send. After a lost acknowledgement the
scheduler checks history but keeps the reservation and pauses new orders unless attribution
can be established. Similar manual orders cannot be picked automatically. Known orders
with neither usable fill records nor corroborated wallet evidence remain reserved.
Order-linked fills reconcile using the fixed
internal fee model even when the exchange omits fee fields. Previously booked fills
retain their original accounting. A legacy pending sell that exceeds its managed BTC
after the modeled fee cannot be reconciled automatically. No cancellation request is
sent when stopping a side. An order
already accepted by Quidax may still fill. Reset and credential changes wait for pending
orders to settle.

The existing schedule claims live accounts by oldest processed tick, with up to three
accounts and an exchange-work budget of about 40 seconds per invocation. At higher
enrollment some accounts will wait for a subsequent tick. Measure capacity and freshness
before broad rollout.
