# BTCPilot — Codex Implementation Contract
Version 1.0 | 7 December 2026
Project location: `C:\btcpilot` (Codex MUST create this directory)

## Mission and non-negotiable outcome
Build a NEW multi-user BTC/NGN automated trading web application, named **BTCPilot**, integrating each user's own Quidax account. After a user signs in with Google, connects Quidax, explicitly authorizes automated trading, sets a maximum NGN allocation (minimum ₦15,000), and enables trading, the system MUST automatically buy and sell BTC without any per-order approval, confirmation dialog, or dependence on an open browser. Real-money trading is DISABLED until the owner explicitly authorizes a controlled live rollout.

This document is the implementation contract. Do not quietly change requirements, copy code from any prior trading application, introduce unnecessary microservices, or mark features complete without passing tests. If a requirement conflicts with documented exchange constraints or free-tier limitations, stop and report the exact conflict, evidence, and options. Never invent exchange API endpoints or order status semantics.

## 1. Product scope
- Google sign-in and isolated per-user accounts, sessions, preferences, Quidax credentials, wallet views, positions, orders, trading history and audit records.
- User provides required Quidax API credentials; server validates connectivity and exchange trading capabilities without placing a trade. Encrypt secrets at rest; never echo, log, or send them to the client after submission. Verify actual credential scope and withdrawal risk; explicit user consent does not eliminate security controls.
- Explicit one-time consent to automated trading and clear risk disclosure; user controls ongoing permission using two independent buttons: Start/Stop Buy and Start/Stop Sell. No per-trade manual approval.
- User chooses a maximum trading allocation in NGN, minimum ₦15,000, subject to actual available NGN and exchange minimums. Split into three equal independent position budgets, handling rounding exactly.
- Each of three positions may independently buy, hold, sell, and re-enter after confirmed closure. All use the same buy signal. At most ONE position is bought per DISTINCT qualifying recovery event.
- Dashboard: user wallet and available NGN; allocation and position budgets; held BTC; executed buy price, fees, effective cost basis, estimated and realized P&L; target sell prices; orders and history; consent and trading toggles; editable sell target for each open position; allocation reset.

## 2. Buy strategy (initial agreed test parameters)
- BTC/NGN only. Rolling 60-minute observation window; dip >=2% from a recent high followed by rebound >=0.5% from the subsequent low.
- Run evaluation on a 15-minute schedule. Four 15-minute snapshots alone may be inadequate for robust 60-minute high/low and event detection: investigate documented historical candles/trades or market-data sources from Quidax, and specify exact candle/window/event semantics before implementation. Do not imply continuous monitoring.
- One buy per distinct event, globally per user, not one per available slot. Persist event identity/deduplication across restarts. Define event closure/rearm deterministically and test against sustained rebounds and repeated scheduler runs.
- Before submitting an order: confirm Buy enabled, user consent, valid credentials, available slot, no unresolved order for that slot, current executable price/depth and age, available NGN, authorized budget, exchange min order and precision.
- Once authorized, execute without human intervention.

## 3. Sell strategy and user overrides
- On each confirmed buy, calculate a default SELL target yielding **2% NET profit after both buy and sell fees**, using actual confirmed net BTC acquired, total NGN acquisition cost and estimated selling fees. Account for spread/slippage in eligibility; actual proceeds may differ. Do not confuse 2% BTC price appreciation with 2% net profit.
- Default behavior: hold through drawdowns, no automatic stop loss, no time-based forced exit, and do not intentionally sell below the 2% net target. BTC recovery is not guaranteed; positions may remain held indefinitely.
- Users may override an individual open position's target NGN-per-BTC price to ANY valid exchange-compliant value, including a price that would realize less than 2% profit, break-even, or a loss. Show estimated NGN and percent P&L before saving; do not block loss-making targets. An override authorizes automatic sale at the chosen target, not immediate unconditional market liquidation. Sell only if Sell enabled. The target applies to that holding ONLY; the next new holding in that slot returns to default 2% net profit.
- Prefer exchange-compliant LIMIT sells at a minimum acceptable price rather than unrestricted market sells. Verify available order types and practical execution; unfilled orders remain pending and must reconcile safely. Changes to a target with an existing open sell order require safe cancellation/replacement and reconciliation, not duplicate sells.

## 4. Start/Stop controls
- Buy ON/Sell ON: normal autonomous trading.
- Buy OFF/Sell ON: no new buy submissions; existing positions may exit.
- Buy ON/Sell OFF: no new sell submissions; buys permitted within budget.
- Buy OFF/Sell OFF: no new orders; holdings remain. Existing submitted orders must be reconciled and cancelled if safely supported; never pretend they were stopped retroactively.
- Controls are persisted, enforced server-side on every run, and take effect independently of browser availability.

## 5. Allocation and reset
- User can enter a new total NGN allocation. Provide a Reset action. The preferred behavior stated by the owner: **do not liquidate existing BTC**; after resolving/cancelling outstanding orders, detach/archive old bot-managed positions, leaving BTC in the customer's Quidax wallet, and initialize three fresh budgets from the new NGN allocation. Do not count detached BTC as NGN or automatically sell it.
- This exact reset policy was proposed but not separately selected through the earlier A/B confirmation; flag it as an explicit owner sign-off item before implementing irreversible behavior.
- Ensure the new budgets can only be spent from available NGN and never exceed user authorization. Account for existing unsettled orders and reservations; reset must be atomic/idempotent and audit logged.

## 6. Quidax adapter: verify against official documentation
Documentation entry points: https://docs.quidax.io/docs/getting-started ; https://docs.quidax.io/reference ; https://docs.quidax.io/llms.txt ; https://quidax.io/developer . Verify current endpoint URLs, API version, request schema, authentication, signature/key requirements, wallet/balance APIs, market data, market/limit order types, create/list/get/cancel order, trade fills, statuses, error codes, rate limits, tick/lot sizes, BTC/NGN minimum notional, and exact maker/taker fees and fee currency. Never infer a live fill from a successful HTTP submission alone.
- Historical reference implementation modeled a 0.1% BUY fee in BTC and a 0.1% SELL fee in NGN; this is a model to VERIFY against official docs and actual fills, not an unquestioned exchange guarantee.
- Persist a durable internal order intent before transmission; use a client idempotency key if Quidax supports one. Persist exchange order ID and correlate status/fills with Quidax. On ambiguous response, reconcile before retry. Never place a second buy for the same intent/event merely because a response was delayed.
- Partial fill: record exact acquired BTC and executed cost, fees, and remaining open quantity; do not assume full fill, discard BTC, or open duplicate exposure. Pending, rejected, cancelled, expired and unknown statuses must have defined transitions. Use decimal arithmetic for all financial values.
- Handle multiple users and scheduler concurrency safely with DB transactions/locks and per-user/per-position idempotency.

## 7. Hosting and system design
- Required cost: free-tier-only for initial proof of concept; scheduled processing approximately every 15 minutes, not continuous real-time monitoring. Do not silently switch to paid infrastructure.
- Codex MUST validate the actual selected provider's free-tier schedule allowance, timing jitter, max runtime, limits, quotas, and reliability before committing to it. If 15-minute execution is not supported, report blocker instead of claiming success. Schedule delays and downtime are possible; no guaranteed 24/7 real-time execution.
- Suggested implementation: modular monolith with React/TypeScript frontend, Python/FastAPI backend, PostgreSQL durable state, and a secure scheduled job endpoint/worker. These are implementation suggestions, not permission to weaken any behavior. Google OAuth/OIDC must validate state, nonce where applicable, token issuer/audience and sessions. Never expose Quidax credentials to client-side code.
- Use database migrations, transaction-safe order intent records, durable position state, audit trail, strict tenant isolation and server-side authorization, rate-limited endpoints, secure secrets configuration and robust operational logs (without credentials).
- Avoid external costs and excessive architecture; do not rely on local laptop or browser for scheduled trading.

## 8. Development stages and delivery gates
**Stage 0 — feasibility:** Research and document actual Quidax API contracts, minimum BTC/NGN order size vs ₦5,000 per slot, fee accounting, market history suitability, free 15-minute scheduling feasibility, and security/withdrawal exposure. Report findings and blockers BEFORE coding the exchange executor.
**Stage 1 — foundation:** Codex creates `C:\btcpilot`, initializes new git repo and app, adds this contract as `docs/BTCPilot_Codex_Handover.md`, sets up Google sign-in, tenant isolation, PostgreSQL, migrations, encrypted credentials and onboarding. No live orders.
**Stage 2 — engine:** Deterministic 60-minute dip/recovery detector, one-buy-per-event dedupe, three-slot ledger, fee-aware target computation, state machine, exchange adapter with mocks, order intent and reconciliation.
**Stage 3 — dashboard:** Allocation, balances, position details, trade history, independent buy/sell toggles, per-position target override, reset with sign-off, and clear error states.
**Stage 4 — simulation:** Comprehensive tests for fees, strategy, concurrency, retries, partial fills, delayed orders, reset, auth isolation and restart recovery; run realistic paper trading without exchange side effects.
**Stage 5 — deployment:** Validate free-tier scheduled execution, secrets, logging, persistence and failure recovery. No real trading until owner expressly authorizes it, after reviewing evidence and risks.

## 9. Acceptance tests — MUST pass before declaring ready
- AUTH-01: Google sign-in works; user A cannot read/modify user B's data or credentials.
- API-01: Valid Quidax credentials connect; invalid credentials block live activation; secrets never appear in logs/client.
- ALLOC-01: Minimum ₦15,000 enforced; exact three-way budget; exchange minimums verified; available NGN and reservations respected.
- BUY-01: Distinct qualifying recovery causes an automatic buy with no confirmation dialog.
- BUY-02: One event cannot buy into more than one position, including across retries and concurrent jobs.
- BUY-03: Buy OFF blocks new buy submissions.
- SELL-01: Default sell target mathematically yields 2% expected NET return after both fees; test with exact Decimal cases.
- SELL-02: User may set higher/lower target, including break-even/loss; estimated P&L is shown; Sell OFF prevents new sell orders.
- SELL-03: After closing an overridden holding, next trade resets to default 2% target.
- ORDER-01: Submitted/unknown/partial/rejected/cancelled/filled statuses reconcile from Quidax IDs without invented fills or duplicates.
- RESET-01: On approved reset policy, old BTC stays in wallet, old positions archive, new budget is established without double-spending or stray orders.
- SCHED-01: Trading runs without a browser, scheduled every ~15 minutes within verified provider constraints, including delayed/missed run recovery.
- SEC-01: Consent, credentials, isolation, authorization and user toggle enforcement tested.
- CAP-01: No execution can spend above user allocation even with parallel runs and unsettled orders.
- RECOVERY-01: Restart and network failures do not repeat orders or corrupt positions.
- LIVE-01: Live mode cannot activate without a separate explicit owner authorization and verified readiness checklist.

## 10. Accountability and working rules for Codex
1. **Create the directory yourself:** `C:\btcpilot`. Do not ask the owner to create it.
2. Do not use prior BTC trading repos as starting codebases. This is a fresh application.
3. Treat this file as immutable baseline requirements; log proposed deviations and request approval first.
4. Proceed one milestone at a time; provide concise evidence: changed files, commands run, test counts/results, blockers, and next step.
5. Do not claim an API is verified unless checked against current official documentation; cite exact docs and distinguish confirmed facts from assumptions.
6. Do not claim the scheduler runs at 15-minute intervals without deployed evidence.
7. No paid hosting or services without explicit approval.
8. Never execute real Quidax orders during development/testing without explicit approval. Keep live trading off by default.
9. No individual order approval workflow after user has completed setup and enabled trading.
10. Do not describe partially implemented functionality as complete.

## 11. First instruction to Codex
Read this handover in full. Start with **Stage 0 feasibility only**, without coding or submitting orders. Verify Quidax API and BTC/NGN minimum order size, 15-minute free-tier scheduling, price history feasibility, and key security risks. Return a concise GO/NO-GO matrix with documentary evidence and any decisions genuinely requiring owner sign-off. After Stage 0 approval, create `C:\btcpilot` yourself and begin Stage 1. Do not require the user to manually create folders.
