"""Deterministic BTC/NGN paper engine. No network or real exchange adapter."""
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from uuid import uuid4

D = Decimal
FEE = D("0.001")
LOT = D("0.00001")
MINIMUM = D("1000")
PENDING = {"submitted", "unknown", "partial"}
FINAL = {"filled", "cancelled", "rejected", "expired"}
MINUTE = 60
INTERVAL = 900


def amount(raw, quantum):
    value = D(raw)
    if not value.is_finite() or value <= 0 or value > D("1000000000000"):
        raise ValueError("Amount outside supported range")
    if value != value.quantize(quantum):
        raise ValueError("Amount has too many decimal places")
    return value


def account():
    return dict(consent=False, buy=False, sell=False, cash=D("150000"), btc=D(0),
                slots=[], archive=[], orders={}, events={}, resets=[], audit=[])


def audit(state, action, **details):
    state["audit"].append(dict(action=action, at=datetime.now(timezone.utc).isoformat(), **details))


def split(total):
    total = amount(total, D("0.01"))
    if total < 15000:
        raise ValueError("Allocation must be at least ₦15,000")
    base, remainder = divmod(int(total * 100), 3)
    return [D(base + (i < remainder)) / 100 for i in range(3)]


def reset(state, total, request_id):
    if request_id in state["resets"]:
        return
    budgets = split(total)
    if sum(budgets) > state["cash"]:
        raise ValueError("Allocation exceeds available paper NGN")
    for order in state["orders"].values():
        if order["status"] in PENDING:
            reconcile_paper(order)
            cancel(state, order)
    state["archive"].extend(state["slots"])
    state["slots"] = [
        dict(id=uuid4().hex, budget=budget, qty=D(0), cost=D(0),
             target=None, holding=None, realized=D(0), buy_value=D(0), buy_qty=D(0), buy_fee=D(0))
        for budget in budgets
    ]
    state["resets"].append(request_id)
    audit(state, "allocation_reset", total=total)


def sell_terms(slot):
    qty = slot["qty"].quantize(LOT, rounding=ROUND_DOWN)
    if qty == 0:
        return qty, None
    target = (slot["cost"] * D("1.02") / (qty * (1 - FEE))).quantize(D(1), rounding=ROUND_UP)
    return qty, slot["target"] if slot["target"] is not None else target


def detect(candles, cutoff):
    return buy_conditions(candles, cutoff)["event"]


def buy_conditions(candles, cutoff):
    """Evaluate finalized one-minute candles and expose the detector's thresholds."""
    history = []
    dip_peak = None
    trough = None
    last_event = None
    rearm_after = -1
    for close_time, high, low, close in candles:
        if close_time > cutoff:
            break
        # Each decision needs a contiguous 60-minute price history.
        if history and close_time - history[-1][0] != MINUTE:
            history.clear()
            trough = None
            last_event = None
        history = [point for point in history if point[0] > close_time - 3600]
        if trough and (trough[0][0] <= close_time - 3600 or trough[1] <= close_time - 3600):
            trough = None
        candidates = [point for point in history if point[0] > rearm_after]
        dip_peak = trough[0] if trough else max(candidates, key=lambda point: (point[1], point[0]), default=None)
        if len(history) == 59:
            if trough and close >= trough[2] * D("1.005") and low >= trough[2]:
                peak, low_time, _ = trough
                last_event = (f"{peak[0]}:{low_time}:{close_time}", close_time, trough)
                rearm_after = close_time
                trough = None
            else:
                if trough and low < trough[2]:
                    trough = (trough[0], close_time, low)
                elif trough is None and candidates:
                    peak = dip_peak
                    if low <= peak[1] * D("0.98"):
                        trough = (peak, close_time, low)
        history.append((close_time, high))
    if len(history) != 60 or history[-1][0] != cutoff:
        return dict(status="unavailable", high=None, dip=None, rebound=None, event=None)
    qualifying = last_event and cutoff - INTERVAL < last_event[1] <= cutoff
    observed = last_event[2] if qualifying else trough
    peak = observed[0] if observed else dip_peak
    return dict(
        status="opportunity" if qualifying else "waiting_rebound" if trough else "waiting_dip",
        high=max(point[1] for point in history),
        dip=peak[1] * D("0.98") if peak else None,
        rebound=observed[2] * D("1.005") if observed else None,
        event=last_event[0] if qualifying else None,
    )


def active(state, slot):
    return next((o for o in state["orders"].values()
                 if o["slot"] == slot["id"] and o["status"] in PENDING), None)


def reserve(state):
    return sum((o["remaining"] * o["limit"] for o in state["orders"].values()
                if o["side"] == "buy" and o["status"] in PENDING), D(0))


def intent(state, slot, side, price, qty, event=None):
    if active(state, slot) or qty <= 0 or qty % LOT or price <= 0 or price % 1:
        raise ValueError("Invalid or overlapping order")
    if qty * price < MINIMUM:
        raise ValueError("Order amount below paper minimum")
    if side == "buy":
        if (not event or event in state["events"] or slot["qty"]
                or qty * price > min(slot["budget"], state["cash"] - reserve(state))):
            raise ValueError("Buy exceeds authorization")
    elif side != "sell" or qty > slot["qty"]:
        raise ValueError("Sell exceeds position")
    key = uuid4().hex
    order = dict(id=key, slot=slot["id"], side=side, limit=price, qty=qty,
                 remaining=qty, status="submitted", fills={}, exchange_id=f"paper-{key}")
    state["orders"][key] = order
    if event:
        state["events"][event] = key
    audit(state, "paper_intent", order=key)
    return order


def fill(state, order, fill_id, qty, price):
    if fill_id in order["fills"]:
        return
    if order["status"] not in PENDING or not 0 < qty <= order["remaining"] or price <= 0:
        raise ValueError("Paper fill conflicts with order")
    slot = next(s for s in state["slots"] if s["id"] == order["slot"])
    value = qty * price
    if order["side"] == "buy":
        if price > order["limit"]:
            raise ValueError("Buy fill exceeds limit")
        fee = qty * FEE
        if not slot["qty"]:
            slot["holding"] = order["id"]
        state["cash"] -= value
        state["btc"] += qty - fee
        slot["qty"] += qty - fee
        slot["cost"] += value
        slot["buy_value"] += value
        slot["buy_qty"] += qty
        slot["buy_fee"] += fee
    else:
        if price < order["limit"] or qty > slot["qty"]:
            raise ValueError("Sell fill conflicts with position or limit")
        fee = value * FEE
        cost = slot["cost"] * qty / slot["qty"]
        state["cash"] += value - fee
        state["btc"] -= qty
        slot["qty"] -= qty
        slot["cost"] -= cost
        realized = value - fee - cost
        slot["realized"] += realized
    order["fills"][fill_id] = dict(qty=qty, price=price, fee=fee,
                                   currency="BTC" if order["side"] == "buy" else "NGN")
    if order["side"] == "sell":
        order["fills"][fill_id]["realized_pnl"] = realized
    order["remaining"] -= qty
    order["status"] = "partial" if order["remaining"] else "filled"
    if order["side"] == "sell" and order["status"] == "filled" and slot["qty"] < LOT:
        # Keep untradeable BTC in the wallet and retain its cost basis in history.
        if slot["qty"]:
            audit(state, "paper_btc_dust", slot=slot["id"], qty=slot["qty"], cost=slot["cost"])
        slot.update(qty=D(0), cost=D(0), target=None, holding=None,
                    buy_value=D(0), buy_qty=D(0), buy_fee=D(0))


def cancel(state, order, status="cancelled"):
    if status not in FINAL - {"filled"} or order["status"] not in PENDING:
        raise ValueError("Invalid paper order transition")
    if order["status"] == "unknown":
        raise ValueError("Unknown paper order must reconcile before cancellation")
    order["status"] = status
    audit(state, "paper_order_terminal", status=status, order=order["id"])


def reconcile_paper(order):
    if order["status"] == "unknown":
        # Atomic paper fills are the simulated venue's durable record.
        order["status"] = "partial" if order["fills"] else "submitted"


def override(state, slot, target):
    target = amount(target, D(1))
    if not slot["qty"]:
        raise ValueError("No open holding")
    order = active(state, slot)
    if order:
        if order["side"] == "buy":
            raise ValueError("Wait for the buy to settle")
        reconcile_paper(order)
        cancel(state, order)
    slot["target"] = target
    audit(state, "paper_target_changed", slot=slot["id"], target=target)


def settle(state, quote):
    """Simulate remaining depth once per quote per order, across restarts."""
    depth, quote_id = dict(buy=quote["ask_qty"], sell=quote["bid_qty"]), str(quote["at"])
    for order in state["orders"].values():
        if order.get("quote_id") == quote_id:
            side = order["side"]
            depth[side] -= order["fills"].get(quote_id, {}).get("qty", D(0))
    for order in state["orders"].values():
        if order["status"] not in PENDING:
            continue
        reconcile_paper(order)
        side = order["side"]
        if not state["consent"] or not state[side]:
            cancel(state, order)
            continue
        if order.get("quote_id") == quote_id:
            continue
        order["quote_id"] = quote_id
        price = quote["ask"] if side == "buy" else quote["bid"]
        eligible = price <= order["limit"] if side == "buy" else price >= order["limit"]
        qty = min(order["remaining"], depth[side]).quantize(LOT, rounding=ROUND_DOWN)
        if eligible and qty > 0:
            fill(state, order, quote_id, qty, price)
            depth[side] -= qty


def evaluate(state, candles, quote, tick, now):
    # Cancel known pending orders even while market data is stale.
    for order in state["orders"].values():
        if (order["status"] in PENDING - {"unknown"}
                and (not state["consent"] or not state[order["side"]])):
            cancel(state, order)
    if not 0 <= now - quote["at"] <= 60 or not 0 <= now - tick < INTERVAL:
        return
    settle(state, quote)
    state["last_quote"] = dict(at=quote["at"], bid=quote["bid"])
    if not state["consent"]:
        return
    event = detect(candles, tick)
    for slot in state["slots"]:
        if active(state, slot):
            continue
        qty, target = sell_terms(slot)
        if (state["sell"] and target is not None and quote["bid"] >= target
                and quote["bid_qty"] >= qty and qty * target >= MINIMUM):
            intent(state, slot, "sell", target, qty)
        elif state["buy"] and not slot["qty"] and event and event not in state["events"]:
            price = quote["ask"].quantize(D(1), rounding=ROUND_UP)
            funding = min(slot["budget"], state["cash"] - reserve(state))
            qty = min(funding / price, quote["ask_qty"]).quantize(LOT, rounding=ROUND_DOWN)
            if qty * price >= MINIMUM:
                intent(state, slot, "buy", price, qty, event)
