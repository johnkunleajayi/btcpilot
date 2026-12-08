"""Live BTC/NGN state, separate from the paper ledger."""
from copy import deepcopy
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_UP
from uuid import uuid4

from .engine import D, FEE, LOT, MINIMUM, PENDING, account, detect, reset
from .quidax import QuidaxConnectionError, decimal, identifier

FINAL = {"done", "cancel", "partially_filled_before_cancelled", "expired"}
OPEN = {"wait", "partial_active", "pending_cancel"}


def fresh_state():
    state = account()
    state.update(cash=D(0), wallet=None, wallet_at=None, error=None)
    return state


def available(wallet, currency):
    entry = wallet[currency]
    return max(D(0), entry["balance"] - entry["locked"])


def update_wallet(state, wallet, now):
    state.update(wallet=wallet, wallet_at=now, cash=available(wallet, "ngn"),
                 btc=wallet["btc"]["balance"])


def pending(state):
    return [order for order in state["orders"].values() if order["status"] in PENDING]


def live_reset(state, total, request_id):
    if pending(state):
        raise ValueError("An exchange order is still being reconciled")
    reset(state, total, request_id)


def sell_quantity(btc):
    return (btc / (1 + FEE)).quantize(LOT, rounding=ROUND_DOWN)


def target(slot):
    qty = sell_quantity(slot["qty"])
    if not qty:
        return qty, None
    if slot["target"] is not None:
        return qty, slot["target"]
    return qty, (slot["cost"] * D("1.02") / qty).quantize(D(1), rounding=ROUND_UP)


def plan_order(state, candles, quote, tick):
    open_orders = pending(state)
    if any(order["status"] == "unknown" for order in open_orders):
        return None
    busy_slots = {order["slot"] for order in open_orders}
    wallet = state["wallet"]
    reserved_btc = sum((o["remaining"] * (1 + FEE)
                        for o in open_orders if o["side"] == "sell"), D(0))
    reserved_ngn = sum((o["remaining"] * o["limit"]                        for o in open_orders if o["side"] == "buy"), D(0))
    if state["sell"]:
        for slot in state["slots"]:
            if slot["id"] in busy_slots:
                continue
            qty, limit = target(slot)
            if (limit is not None and quote["bid"] >= limit and quote["bid_qty"] >= qty
                    and qty * limit >= MINIMUM
                    and qty * (1 + FEE) <= available(wallet, "btc") - reserved_btc):
                return create_intent(state, slot, "sell", limit, qty, tick)
    if not state["buy"]:
        return None
    event = detect(candles, tick)
    if event is None or event in state["events"]:
        return None
    limit = quote["ask"].quantize(D(1), rounding=ROUND_UP)
    for slot in state["slots"]:
        if slot["qty"] or slot["id"] in busy_slots:
            continue
        funded = min(slot["budget"], state["cash"] - reserved_ngn)
        qty = min(funded / limit, quote["ask_qty"]).quantize(LOT, rounding=ROUND_DOWN)
        if qty * limit >= MINIMUM:
            return create_intent(state, slot, "buy", limit, qty, tick, event)
    return None


def create_intent(state, slot, side, limit, qty, tick, event=None):
    key = uuid4().hex
    state["orders"][key] = dict(id=key, slot=slot["id"], side=side, limit=limit,
                                qty=qty, remaining=qty, status="unknown", exchange_id=None,
                                fills={}, wallet_before=deepcopy(state["wallet"]), tick=tick)
    if event:
        state["events"][event] = key
    return key


def market_id(data):
    market = data.get("market")
    return market.get("id") if isinstance(market, dict) else market


def history_candidates(order, rows):
    """Count plausible matches without adopting an unproven exchange order."""
    count = 0
    for data in rows:
        if market_id(data) != "btcngn" or data.get("side") != order["side"]:
            continue
        try:
            created = datetime.fromisoformat(data.get("created_at", ""))
            if created.utcoffset() is None:
                continue
            if (order["tick"] <= created.timestamp() < order["tick"] + 900
                    and units(data.get("origin_volume"), "btc") == order["qty"]
                    and units(data.get("price"), "ngn") == order["limit"]):
                count += 1
        except (QuidaxConnectionError, TypeError, ValueError, OverflowError):
            continue
    return count


def units(value, currency):
    if not isinstance(value, dict) or str(value.get("unit", "")).lower() != currency:
        raise QuidaxConnectionError("Quidax fill currency or units are unavailable")
    return decimal(value.get("amount"))


def reconcile(state, order, data):
    """Book order-linked fills using the fixed BTC fee model."""
    if (market_id(data) != "btcngn" or data.get("side") != order["side"]
            or identifier(data.get("id")) != order["exchange_id"]):
        raise QuidaxConnectionError("Quidax order does not match its internal intent")
    status = data.get("status")
    if status not in FINAL | OPEN:
        raise QuidaxConnectionError("Quidax returned an unsupported order state")
    executed = units(data.get("executed_volume"), "btc")
    trades = data.get("trades", [] if executed == 0 else None)
    if not isinstance(trades, list) or executed > order["qty"]:
        raise QuidaxConnectionError("Quidax order fills are unavailable")

    slot = next(s for s in state["slots"] if s["id"] == order["slot"])
    updated, fills = deepcopy(slot), deepcopy(order["fills"])
    seen = set()
    total = D(0)
    for trade in trades:
        if not isinstance(trade, dict):
            raise QuidaxConnectionError("Quidax returned an invalid fill")
        key = identifier(trade.get("id"))
        if key in seen or market_id(trade) != "btcngn":
            raise QuidaxConnectionError("Quidax returned conflicting fills")
        seen.add(key)
        qty = units(trade.get("volume"), "btc")
        gross = units(trade.get("total"), "ngn")
        price = units(trade.get("price"), "ngn")
        if not qty or not gross or not price:
            raise QuidaxConnectionError("Quidax returned invalid fill totals")
        fill = dict(qty=qty, price=price, gross=gross)
        total += qty
        if previous := fills.get(key):
            if any(previous.get(field) != value for field, value in fill.items()):
                raise QuidaxConnectionError("Quidax changed a recorded fill")
            continue
        fee = qty * FEE
        fill.update(fee=fee, currency="btc", fee_source="modeled")
        if order["side"] == "buy":
            net_qty = qty - fee
            if price > order["limit"] or updated["cost"] + gross > updated["budget"]:
                raise QuidaxConnectionError("Quidax purchase exceeded the reserved budget or price")
            updated["qty"] += net_qty
            updated["cost"] += gross
            updated["buy_value"] += gross
            updated["buy_qty"] += qty
            updated["buy_fee"] += fee
            updated["holding"] = order["id"]
        else:
            debit = qty + fee
            if price < order["limit"] or debit > updated["qty"]:
                raise QuidaxConnectionError("Quidax sale exceeded the managed position or price limit")
            cost = updated["cost"] * debit / updated["qty"]
            updated["qty"] -= debit
            updated["cost"] -= cost
            updated["realized"] += gross - cost
        fills[key] = fill

    if total != executed or not set(order["fills"]).issubset(seen) or (status == "done" and not executed):
        raise QuidaxConnectionError("Quidax execution totals cannot yet be reconciled")
    slot.update(updated)
    after = deepcopy(state["wallet"])
    before = order["wallet_before"]
    delta = {currency: after[currency]["balance"] - before[currency]["balance"]
             for currency in ("btc", "ngn")}
    order.update(fills=fills, remaining=order["qty"] - executed, wallet_after=after, wallet_delta=delta,
                 status=("filled" if status == "done" else "cancelled") if status in FINAL else
                        ("partial" if executed else "submitted"))
    if order["side"] == "sell" and status in FINAL and not sell_quantity(slot["qty"]):
        if slot["qty"]:
            order["detached_dust"] = {"qty": slot["qty"], "cost": slot["cost"]}
            slot["realized"] -= slot["cost"]
        slot.update(qty=D(0), cost=D(0), target=None, holding=None, buy_value=D(0),
                    buy_qty=D(0), buy_fee=D(0), buy_fee_ngn=D(0))
