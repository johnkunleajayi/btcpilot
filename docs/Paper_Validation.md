# BTCPilot paper validation

7 December 2026

## Architecture correction

The root exports a FastAPI application. The separate `frontend/` project builds a React and TypeScript client with Tailwind CSS. The frontend uses a same-origin rewrite to the backend. Both projects have independent Vercel configurations. The backend declares a Hobby-compatible quarter-hour Vercel Schedule and processes the original scheduled timestamp within the active interval.

`engine.py`, `scheduler.py`, `security.py` and `migrations/001_foundation.sql` retain the paper simulation and database layout. The database connection now requires a direct Neon endpoint and TLS. The baseline contract remains unchanged.

The existing engine tests exercise fees, event deduplication, budget reservations, partial fills, order lifecycle, target replacement, overrides and resets. API coverage includes Google state, nonce and PKCE with a stubbed provider, CSRF, Decimal-as-string payloads, holding-specific loss previews, and original-tick handling for delayed or stale Vercel requests. Frontend tests cover Google navigation, all three position cards, independent controls, sell preview and save, and exact allocation/reset payloads.

The three migration and transaction integration tests are preserved and require a disposable direct Neon DSN. Their prior passing run used local disposable PostgreSQL against the Flask revision. That earlier result does not verify the corrected FastAPI deployment or Neon configuration.

## Test results

- `python -m unittest discover -s work/app -v` passed 20 API and engine tests. Three Neon integration tests were skipped because `BTCPILOT_TEST_DATABASE` was unset.
- `npm test` passed all four React tests. `npm run build` passed TypeScript checking and produced a Vite bundle with Tailwind CSS.
- The frontend Vercel configuration loaded with a sample HTTPS backend origin and generated the expected `/api/*` rewrite.

## Deployment checks still open

A disposable Neon integration run, genuine Google sign-in through the frontend rewrite, and an observed run on Vercel Hobby are pending. No projects were deployed. The app has no real Quidax executor and uses simulated exchange inputs.

## Repository layout update

The FastAPI entry point is now `backend/app/main.py`, and the migration directory is `backend/migrations/`. Run the Python suite from `backend/` with `python -m unittest discover -s tests -v`. The React page, position component, API client and theme are under `frontend/src/`. Use `backend/` and `frontend/` as the Vercel project roots.

After the move, the backend suite passed 20 tests and skipped the three Neon integration tests because no disposable Neon URL was configured. All four frontend tests, the standalone TypeScript check, and the production build passed. The Vercel scheduler route, frontend rewrite, and migration file path were checked locally without a deployment or database connection.
