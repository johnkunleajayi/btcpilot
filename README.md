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
