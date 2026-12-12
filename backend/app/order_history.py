"""Read-only projection of the order ledger and its timestamp provenance."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal

ZERO = Decimal(0)


def timestamp(value):
    try:
        if type(value) is int:
            return datetime.fromtimestamp(value, timezone.utc)
        if isinstance(value, str):
            date = datetime.fromisoformat(value)
            if date.utcoffset() is not None:
                return date.astimezone(timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def mark(value, source):
    at = timestamp(value)
    return {"at": at.isoformat(), "source": source} if at else None


def record_exchange_observation(order, data):
    """Store only timestamp metadata from successfully reconciled, matched records."""
    for field, key in (("created_at", "exchange_created_at"), ("done_at", "exchange_completed_at")):
        at = timestamp(data.get(field))
        if at:
            order.setdefault(key, at.isoformat())
    trades = data.get("trades")
    if isinstance(trades, list):
        for trade in trades:
            if not isinstance(trade, dict):
                continue
            key = trade.get("id")
            if type(key) not in (str, int) or str(key) == "wallet:buy":
                continue
            fill = order["fills"].get(str(key))
            at = timestamp(trade.get("created_at"))
            if fill is not None and at:
                fill.setdefault("execution_at", at.isoformat())


def summarize_orders(state, *, live):
    positions = {slot["id"]: index + 1 for index, slot in enumerate(state["slots"])}
    # Allocations archive full three-slot groups in their original order.
    archive = state.get("archive", [])
    if len(archive) % 3 == 0:
        positions.update({slot["id"]: index % 3 + 1 for index, slot in enumerate(archive)})
    audits = defaultdict(dict)
    if not live:
        for record in state.get("audit", []):
            if record.get("order") and record["action"] in {"paper_intent", "paper_order_terminal"}:
                audits[record["order"]][record["action"]] = record.get("at")

    rows = []
    for order in state["orders"].values():
        audit = audits[order["id"]]
        fills = order["fills"]
        qty = sum((fill["qty"] for fill in fills.values()), ZERO)
        gross = sum((fill.get("gross", fill["qty"] * fill["price"]) for fill in fills.values()), ZERO)
        fees = defaultdict(lambda: ZERO)
        fill_dates = []
        for key, fill in fills.items():
            source = ({"reported": "confirmed", "modeled": "modeled"}.get(fill.get("fee_source"), "recorded")
                      if live else "simulated")
            fees[(fill["currency"].upper(), source)] += fill["fee"]
            value = fill.get("execution_at") if live else int(key) if key.isascii() and key.isdecimal() and len(key) == 10 else None
            at = timestamp(value)
            if at:
                fill_dates.append(at)

        created = mark(order.get("exchange_created_at"), "exchange_created") if live else mark(
            audit.get("paper_intent"), "simulated_created")
        submitted = mark(order.get("submitted_at"), "submission_attempt") if live else None
        intent = mark(order.get("tick"), "scheduled_intent") if live else None
        reconciled = mark(order.get("reconciled_at"), "reconciled") if live else None
        completed = mark(order.get("exchange_completed_at"), "exchange_completed") if live else mark(
            audit.get("paper_order_terminal"), "simulated_terminal")
        execution = None
        if fill_dates:
            source = "simulated_quote" if not live else (
                "exchange_fill" if len(fill_dates) == len(fills) else "exchange_fill_partial_times")
            execution = mark(max(fill_dates).isoformat(), source)

        observed = execution or completed or reconciled or submitted or created or intent
        pnl = None
        if order["side"] == "sell" and order["status"] not in {"submitted", "partial", "unknown"}:
            if fills and all("realized_pnl" in fill for fill in fills.values()):
                pnl = sum((fill["realized_pnl"] for fill in fills.values()), ZERO)
        rows.append({
            **{key: order[key] for key in ("id", "side", "qty", "status", "limit", "exchange_id", "remaining", "fills")},
            "position": positions.get(order["slot"]),
            "filled_qty": qty, "trade_value": gross if qty else None, "average_price": gross / qty if qty else None,
            "average_source": "wallet" if live and "wallet:buy" in fills else "fills",
            "fees": [{"currency": currency, "source": source, "amount": amount}
                     for (currency, source), amount in sorted(fees.items())],
            "realized_pnl": pnl, "realized_modeled": live and any(source == "modeled" for _, source in fees),
            "history_time": observed, "history_times": [item for item in
                (execution, completed, reconciled, submitted, created, intent) if item is not None],
            "sort_at": (submitted or created or intent or observed or {}).get("at", ""),
        })
    rows.sort(key=lambda row: (row["sort_at"], row["id"]), reverse=True)
    for row in rows:
        row.pop("sort_at")
    return rows
