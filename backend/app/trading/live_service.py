"""Coordinates live account transactions and runs from the existing schedule."""
import json
import time
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from cryptography.exceptions import InvalidTag

from ..order_history import record_exchange_observation
from ..store import decode, record
from .engine import D, amount
from .live import WALLET_FILL, fresh_state, history_candidates, live_reset, pending, plan_order, reconcile, sale_terms, update_wallet
from .quidax import Quidax, QuidaxConnectionError, fresh_quote


class LiveService:
    def __init__(self, store, vault, enabled, client_factory=Quidax):
        self.store = store
        self.vault = vault
        self.enabled = enabled
        self.client_factory = client_factory

    @contextmanager
    def edit(self, user):
        with self.store.connect() as conn:
            conn.execute("""
                INSERT INTO pilot_live_accounts(user_id,state) VALUES (%s,%s)
                ON CONFLICT DO NOTHING
            """, (user, record(fresh_state())))
            owner, encrypted, state, tick = conn.execute("""
                SELECT exchange_user,ciphertext,state::text,last_tick
                FROM pilot_live_accounts WHERE user_id=%s FOR UPDATE
            """, (user,)).fetchone()
            row = dict(owner=owner, encrypted=encrypted, state=json.loads(state, object_hook=decode), tick=tick)
            yield row
            conn.execute("""
                UPDATE pilot_live_accounts SET exchange_user=%s,ciphertext=%s,state=%s,last_tick=%s
                WHERE user_id=%s
            """, (row["owner"], row["encrypted"], record(row["state"]), row["tick"], user))

    def get(self, user):
        with self.store.connect() as conn:
            row = conn.execute("""
                SELECT exchange_user IS NOT NULL,state::text FROM pilot_live_accounts WHERE user_id=%s
            """, (user,)).fetchone()
        return (row[0], json.loads(row[1], object_hook=decode)) if row else (False, fresh_state())

    def client(self, user, row):
        if not row["encrypted"] or self.vault is None:
            raise QuidaxConnectionError("Connect your Quidax account first")
        try:
            return self.client_factory(self.vault.open(user, row["encrypted"]))
        except (InvalidTag, ValueError, UnicodeError):
            raise QuidaxConnectionError("Quidax credentials could not be decrypted") from None

    def refresh(self, row, client):
        owner, wallet = client.snapshot()
        if owner != row["owner"]:
            raise QuidaxConnectionError("Quidax account identity changed")
        update_wallet(row["state"], wallet, int(time.time()))

    def credential(self, user, operation, api_key):
        if self.vault is None:
            raise QuidaxConnectionError("Quidax credential storage is not configured")
        replacement = self.client_factory(api_key).snapshot() if operation == "connect" else None
        with self.edit(user) as row:
            state = row["state"]
            if pending(state):
                raise ValueError("Credentials cannot change while an exchange order is unresolved")
            holds_btc = any(s["qty"] for s in state["slots"])
            if holds_btc and (replacement is None or replacement[0] != row["owner"]):
                raise ValueError("Reset the managed positions before disconnecting or changing accounts")
            if replacement:
                owner, wallet = replacement
                if owner != row["owner"]:
                    state["archive"].extend(state["slots"])
                    state["slots"] = []
                update_wallet(state, wallet, int(time.time()))
                row.update(owner=owner, encrypted=self.vault.seal(user, api_key))
            else:
                row.update(owner=None, encrypted=None)
                state["archive"].extend(state["slots"])
                state.update(slots=[], wallet=None, wallet_at=None, cash=D(0), btc=D(0))
            state.update(buy=False, sell=False, error=None)

    def action(self, user, operation, payload):
        with self.edit(user) as row:
            state = row["state"]
            if operation in {"buy", "sell"} and payload.enable is not None:
                if payload.enable and (not self.enabled or not row["encrypted"] or not state["slots"]):
                    raise ValueError("Live execution must be enabled and a Quidax account and allocation configured")
                state[operation] = payload.enable
            elif operation == "reset":
                if not payload.allocation or not payload.reset_id:
                    raise ValueError("Enter a valid allocation")
                if payload.reset_id not in state["resets"]:
                    self.refresh(row, self.client(user, row))
                    live_reset(state, Decimal(payload.allocation), payload.reset_id)
            elif operation in {"preview", "target"}:
                slot = next((s for s in state["slots"] if s["id"] == payload.slot), None)
                if not slot or not slot["holding"] or slot["holding"] != payload.holding:
                    raise ValueError("This live holding changed")
                sale = sale_terms(slot)
                qty = sale.qty
                price = amount(payload.price or "", Decimal(1))
                if not qty:
                    raise ValueError("No sellable BTC in this position")
                if operation == "preview":
                    profit = qty * price - sale.basis
                    return dict(slot=slot["id"], holding=slot["holding"], qty=qty, target=price,
                                profit=profit, percent=100 * profit / sale.basis if sale.basis else D(0))
                if any(o["slot"] == slot["id"] for o in pending(state)):
                    raise ValueError("Wait for the current exchange order to finish before editing its target")
                slot["target"] = price
            elif operation == "refresh":
                self.refresh(row, self.client(user, row))
                state["error"] = None
            else:
                raise ValueError("Live action not found")
        return {"ok": True}

    def run_tick(self, tick):
        if self.vault is None:
            return 0
        with self.store.connect() as conn:
            users = conn.execute("""
                SELECT user_id FROM pilot_live_accounts
                WHERE ciphertext IS NOT NULL AND (last_tick IS NULL OR last_tick < %s)
                AND (state->>'buy' = 'true' OR state->>'sell' = 'true' OR EXISTS (
                    SELECT 1 FROM jsonb_each(state->'orders') AS item
                    WHERE item.value->>'status' IN ('unknown','submitted','partial')
                ))
                ORDER BY last_tick NULLS FIRST,user_id LIMIT 3
            """, (tick,)).fetchall()
        processed = 0
        deadline = time.monotonic() + 40
        for (user,) in users:
            if time.monotonic() >= deadline or time.time() - tick >= 900:
                break
            processed += self.run_account(user, tick, deadline)
        return processed

    def run_account(self, user, tick, deadline=None):
        intent = None
        recovered_buy = False
        with self.edit(user) as row:
            if not row["encrypted"] or (row["tick"] is not None and row["tick"] >= tick):
                return 0
            row["tick"] = tick
            state = row["state"]
            state["market_error"] = None
            try:
                client = self.client(user, row)
                client.deadline = deadline
                self.refresh(row, client)
                for order in pending(state):
                    if order["exchange_id"]:
                        data = client.order(order["exchange_id"])
                        before = (order["status"], order["remaining"])
                        reconcile(state, order, data)
                        if before != (order["status"], order["remaining"]):
                            order["reconciled_at"] = int(time.time())
                        record_exchange_observation(order, data)
                        recovered_buy |= WALLET_FILL in order["fills"] and order["status"] == "filled"
                    else:
                        # This endpoint has no documented client idempotency field.
                        # A plausible history match cannot prove we created that order.
                        matches = client.history()
                        order["history_checked"] = tick
                        order["history_candidates"] = history_candidates(order, matches.values())
                        order["wallet_after"] = state["wallet"]
                if any(order["status"] == "unknown" for order in pending(state)):
                    state["error"] = "An exchange submission is unresolved. New orders are paused."
                elif self.enabled and (state["buy"] or state["sell"]):
                    state["error"] = None
                    candles = []
                    if state["buy"] and not recovered_buy:
                        try:
                            candles = client.candles(tick)
                        except QuidaxConnectionError as exc:
                            state["market_error"] = str(exc)
                    try:
                        quote = client.quote()
                    except QuidaxConnectionError as exc:
                        state["market_error"] = str(exc)
                    else:
                        state["last_quote"] = quote
                        intent = plan_order(state, candles, quote, tick, allow_buy=not recovered_buy)
                else:
                    state["error"] = None
            except (QuidaxConnectionError, InvalidOperation) as exc:
                state["error"] = str(exc) if isinstance(exc, QuidaxConnectionError) else "Invalid exchange amount"

        for attempt in range(3):
            if intent is None:
                break
            # Only this invocation can transmit the intent, and only after its reservation commits.
            with self.edit(user) as row:
                state = row["state"]
                order = state["orders"][intent]
                if (not self.enabled or not state[order["side"]] or row["tick"] != tick
                        or time.time() - tick >= 900 or time.time() - state["wallet_at"] > 60
                        or not fresh_quote(quote, time.time())
                        or (deadline is not None and time.monotonic() >= deadline - 1)):
                    order["status"] = "cancelled"
                    break
                try:
                    client = self.client(user, row)
                    client.deadline = deadline
                    order["submitted_at"] = int(time.time())
                    order["exchange_id"] = client.submit(order)
                    order["status"] = "submitted"
                except QuidaxConnectionError:
                    state["error"] = "An exchange submission is unresolved. New orders are paused."
                    break
                depth = "ask_qty" if order["side"] == "buy" else "bid_qty"
                quote[depth] = max(D(0), quote[depth] - order["qty"])
                intent = plan_order(state, candles, quote, tick, allow_buy=not recovered_buy) if attempt < 2 else None
        return 1
