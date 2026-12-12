"""Live BTC/NGN state, separate from the paper ledger."""
from copy import deepcopy
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_UP
from typing import NamedTuple
from uuid import uuid4

from .engine import D, FEE, LOT, MINIMUM, PENDING, account, detect, reset
from .quidax import QuidaxConnectionError, decimal, identifier

FINAL = {"done", "cancel", "partially_filled_before_cancelled", "expired"}
OPEN = {"wait", "partial_active", "pending_cancel"}
WALLET_FILL = "wallet:buy"
CENT = D("0.01")


def buy_ceiling(qty, limit):
    return qty * limit * (1 + FEE)


def buy_reservation(order):
    return buy_ceiling(order["remaining"], order["limit"]) if "total_budget" in order else (
        order["remaining"] * order["limit"]
    )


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


class Sale(NamedTuple):
    qty: D
    btc_fee: D
    debit: D
    basis: D
    residual_qty: D
    residual_basis: D


def sale_terms(slot, qty=None, btc_fee=None):
    if qty is None:
        qty = sell_quantity(slot["qty"])
    if btc_fee is None:
        btc_fee = qty * FEE
    debit = qty + btc_fee
    if debit > slot["qty"]:
        raise QuidaxConnectionError("Quidax sale exceeded the managed position")
    basis = slot["cost"] * debit / slot["qty"] if debit else D(0)
    return Sale(qty, btc_fee, debit, basis, slot["qty"] - debit, slot["cost"] - basis)


def target(slot, sale=None):
    if sale is None:
        sale = sale_terms(slot)
    if not sale.qty:
        return sale.qty, None
    if slot["target"] is not None:
        return sale.qty, slot["target"]
    return sale.qty, (max(MINIMUM, sale.basis * D("1.02")) / sale.qty).quantize(D(1), rounding=ROUND_UP)


def retained(state, slot):
    dust = [order["detached_dust"] for order in state["orders"].values()
            if order["slot"] == slot["id"] and "detached_dust" in order]
    return sum((lot["qty"] for lot in dust), D(0)), sum((lot["cost"] for lot in dust), D(0))


def buying_allowance(state, slot):
    return max(D(0), slot["budget"] - slot["cost"] - retained(state, slot)[1])


def plan_order(state, candles, quote, tick, *, allow_buy=True):
    open_orders = pending(state)
    # Keep a pending buy's wallet baseline free of overlapping BTCPilot activity.
    if any(order["status"] == "unknown" or order["side"] == "buy" for order in open_orders):
        return None
    busy_slots = {order["slot"] for order in open_orders}
    wallet = state["wallet"]
    reserved_btc = sum((o["remaining"] * (1 + FEE)
                        for o in open_orders if o["side"] == "sell"), D(0))
    if state["sell"]:
        for slot in state["slots"]:
            if slot["id"] in busy_slots:
                continue
            sale = sale_terms(slot)
            qty, limit = target(slot, sale)
            if (limit is not None and quote["bid"] >= limit and quote["bid_qty"] >= qty
                    and qty * limit >= MINIMUM
                    and sale.debit <= available(wallet, "btc") - reserved_btc):
                return create_intent(state, slot, "sell", limit, qty, tick)
    if not allow_buy or not state["buy"] or open_orders:
        return None
    event = detect(candles, tick)
    if event is None or event in state["events"]:
        return None
    limit = quote["ask"].quantize(D(1), rounding=ROUND_UP)
    for slot in state["slots"]:
        if slot["qty"] or slot["id"] in busy_slots:
            continue
        funded = min(buying_allowance(state, slot), state["cash"])
        qty = min(funded / buy_ceiling(D(1), limit), quote["ask_qty"]).quantize(LOT, rounding=ROUND_DOWN)
        if qty * limit >= MINIMUM and buy_ceiling(qty, limit) <= funded:
            return create_intent(state, slot, "buy", limit, qty, tick, event, total_budget=funded)
    return None


def create_intent(state, slot, side, limit, qty, tick, event=None, *, total_budget=None):
    key = uuid4().hex
    state["orders"][key] = dict(id=key, slot=slot["id"], side=side, limit=limit,
                                qty=qty, remaining=qty, status="unknown", exchange_id=None,
                                fills={}, wallet_before=deepcopy(state["wallet"]), tick=tick)
    if total_budget is not None:
        state["orders"][key].update(total_budget=total_budget, wallet_exclusive=True,
                                    baseline_at=state["wallet_at"])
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


def reconcile_wallet_buy(state, order, data, executed, status):
    """Recognize a cumulative purchase only when matched order and wallet agree."""
    if not executed:
        raise QuidaxConnectionError("Quidax execution totals cannot yet be reconciled")
    fills = order["fills"]
    recorded_qty = sum((fill["qty"] for fill in fills.values()), D(0))
    recorded_cost = sum((fill["gross"] for fill in fills.values()), D(0))
    if executed < recorded_qty or (executed == recorded_qty and WALLET_FILL not in fills):
        raise QuidaxConnectionError("Quidax execution totals cannot yet be reconciled")

    before, after = order["wallet_before"], state["wallet"]
    if executed > recorded_qty:
        exclusive = order.get("wallet_exclusive", len(state["orders"]) == 1)
        if not exclusive or any(before[currency]["locked"] for currency in ("btc", "ngn")):
            raise QuidaxConnectionError("Wallet changes cannot be attributed to this buy")
        btc = after["btc"]["balance"] - before["btc"]["balance"]
        cost = before["ngn"]["balance"] - after["ngn"]["balance"]
        average = units(data.get("avg_price"), "ngn")
        remaining = order["qty"] - executed
        # The wallet balance is total NGN. A change in locked NGN alone is never expenditure.
        if (btc != executed * (1 - FEE) or after["btc"]["locked"] or not average
                or average > order["limit"] or abs(cost - executed * average) > CENT / 2
                or not recorded_cost < cost
                or after["ngn"]["locked"] > buy_ceiling(remaining, order["limit"]) + CENT / 2):
            raise QuidaxConnectionError("Wallet changes cannot be attributed to this buy")

        slot = next(s for s in state["slots"] if s["id"] == order["slot"])
        spent = cost - recorded_cost
        if cost > order.get("total_budget", slot["budget"]) or spent > buying_allowance(state, slot):
            raise QuidaxConnectionError("Quidax purchase exceeded the authorized budget")
        new_qty = executed - recorded_qty
        fee = new_qty * FEE
        previous = fills.get(WALLET_FILL, {"qty": D(0), "gross": D(0), "fee": D(0)})
        wallet_qty, wallet_cost = previous["qty"] + new_qty, previous["gross"] + spent
        fills[WALLET_FILL] = dict(qty=wallet_qty, gross=wallet_cost, price=wallet_cost / wallet_qty,
                                  fee=previous["fee"] + fee, currency="btc", fee_source="modeled")
        slot["qty"] += new_qty - fee
        slot["cost"] += spent
        slot["buy_value"] += spent
        slot["buy_qty"] += new_qty
        slot["buy_fee"] += fee
        slot["holding"] = order["id"]

    update_order_snapshot(state, order, fills, executed, status)
    order["exchange_status"] = status
    if executed == order["qty"] and not after["ngn"]["locked"]:
        # The entire submitted quantity is accounted for, with no funds left locked.
        order["status"] = "filled"


def update_order_snapshot(state, order, fills, executed, status):
    after = deepcopy(state["wallet"])
    before = order["wallet_before"]
    delta = {currency: after[currency]["balance"] - before[currency]["balance"]
             for currency in ("btc", "ngn")}
    order.update(fills=fills, remaining=order["qty"] - executed, wallet_after=after, wallet_delta=delta,
                 status=("filled" if status == "done" else "cancelled") if status in FINAL else
                        ("partial" if executed else "submitted"))
    if order["side"] == "buy" and executed:
        net = executed - sum((f["fee"] for f in fills.values() if f["currency"] == "btc"), D(0))
        cost = sum((f["gross"] + (f["fee"] if f["currency"] == "ngn" else D(0))
                    for f in fills.values()), D(0))
        if net > 0:
            order["effective_buy_price"] = cost / net


def reconcile(state, order, data):
    """Book order-linked fills using the fixed BTC fee model."""
    if (market_id(data) != "btcngn" or data.get("side") != order["side"]
            or identifier(data.get("id")) != order["exchange_id"]):
        raise QuidaxConnectionError("Quidax order does not match its internal intent")
    status = data.get("status")
    if status not in FINAL | OPEN:
        raise QuidaxConnectionError("Quidax returned an unsupported order state")
    executed = units(data.get("executed_volume"), "btc")
    trades = data.get("trades")
    if executed > order["qty"]:
        raise QuidaxConnectionError("Quidax execution exceeds the submitted quantity")
    if order["side"] == "buy" and executed:
        try:
            reconcile_wallet_buy(state, order, data, executed, status)
        except QuidaxConnectionError:
            if WALLET_FILL in order["fills"] or trades in (None, []):
                raise
            # Order-linked trades remain usable when wallet evidence is delayed.
        else:
            return
    if trades is None and not executed:
        trades = []
    if not isinstance(trades, list):
        raise QuidaxConnectionError("Quidax order fills are unavailable")

    slot = next(s for s in state["slots"] if s["id"] == order["slot"])
    updated, fills = deepcopy(slot), deepcopy(order["fills"])
    seen = set()
    total = D(0)
    for trade in trades:
        if not isinstance(trade, dict):
            raise QuidaxConnectionError("Quidax returned an invalid fill")
        key = identifier(trade.get("id"))
        if trade.get("market") is not None and market_id(trade) != "btcngn":
            raise QuidaxConnectionError("Quidax returned conflicting fills")
        qty = units(trade.get("volume"), "btc")
        gross = units(trade.get("total"), "ngn")
        price = units(trade.get("price"), "ngn")
        if not qty or not gross or not price:
            raise QuidaxConnectionError("Quidax returned invalid fill totals")
        fill = dict(qty=qty, price=price, gross=gross)
        if key in seen:
            if any(fills[key].get(field) != value for field, value in fill.items()):
                raise QuidaxConnectionError("Quidax returned conflicting fills")
            continue
        seen.add(key)
        total += qty
        if order["side"] == "sell" and trade.get("fee") is not None:
            fee_data = trade["fee"]
            currency = str(fee_data.get("unit", "")).lower() if isinstance(fee_data, dict) else ""
            if currency not in {"btc", "ngn"}:
                raise QuidaxConnectionError("Quidax reported an unsupported sell fee")
            fill.update(fee=units(fee_data, currency), currency=currency, fee_source="reported")
        if previous := fills.get(key):
            compared = {k: v for k, v in fill.items() if k not in {"fee", "currency", "fee_source"}
                        or previous.get("fee_source") == "reported"}
            if any(previous.get(field) != value for field, value in compared.items()):
                raise QuidaxConnectionError("Quidax changed a recorded fill")
            continue
        if "fee" not in fill:
            fill.update(fee=qty * FEE, currency="btc", fee_source="modeled")
        fee = fill["fee"]
        if order["side"] == "buy":
            net_qty = qty - fee
            if (price > order["limit"] or gross > buying_allowance(state, updated)
                    or updated["cost"] + gross > order.get("total_budget", updated["budget"])):
                raise QuidaxConnectionError("Quidax purchase exceeded the reserved budget or price")
            updated["qty"] += net_qty
            updated["cost"] += gross
            updated["buy_value"] += gross
            updated["buy_qty"] += qty
            updated["buy_fee"] += fee
            updated["holding"] = order["id"]
        else:
            sale = sale_terms(updated, qty, fee if fill["currency"] == "btc" else D(0))
            proceeds = gross - fee if fill["currency"] == "ngn" else gross
            if price < order["limit"] or proceeds < 0:
                raise QuidaxConnectionError("Quidax sale exceeded the price or proceeds limit")
            updated["qty"] = sale.residual_qty
            updated["cost"] = sale.residual_basis
            fill["realized_pnl"] = proceeds - sale.basis
            updated["realized"] += fill["realized_pnl"]
        fills[key] = fill

    if total != executed or not set(order["fills"]).issubset(seen) or (status == "done" and not executed):
        raise QuidaxConnectionError("Quidax execution totals cannot yet be reconciled")
    slot.update(updated)
    update_order_snapshot(state, order, fills, executed, status)
    if order["side"] == "sell" and status in FINAL and not sell_quantity(slot["qty"]):
        if slot["qty"]:
            order["detached_dust"] = {"qty": slot["qty"], "cost": slot["cost"]}
        slot.update(qty=D(0), cost=D(0), target=None, holding=None, buy_value=D(0),
                    buy_qty=D(0), buy_fee=D(0), buy_fee_ngn=D(0))
