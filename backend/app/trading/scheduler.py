"""One authenticated scheduler invocation processes one UTC quarter-hour."""
import json
from decimal import Decimal
from pathlib import Path

from .engine import evaluate, settle


def synthetic_market(tick, now):
    """Repeatable paper-only market with a recovery and later profitable exit."""
    base = Decimal("75000000")

    def price(at):
        phase = (at // 60) % 240
        if 60 <= phase < 68:
            return base * Decimal("0.975")
        if 68 <= phase < 90:
            return base * Decimal("0.983")
        if 90 <= phase < 150:
            return base * Decimal("1.25")
        return base

    start = tick - tick % 14400 - 3600
    candles = [(at, price(at), price(at), price(at)) for at in range(start, tick + 1, 60)]
    mid = price(now)
    quote = dict(at=now, bid=mid - 10000, ask=mid + 10000,
                 bid_qty=Decimal("0.1"), ask_qty=Decimal("0.1"))
    return candles, quote


def fixture(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal)
    candles = [(t, Decimal(h), Decimal(l), Decimal(c)) for t, h, l, c in raw["candles"]]
    for index, (at, high, low, close) in enumerate(candles):
        if (at % 60 or (index and at <= candles[index - 1][0])
                or not all(value.is_finite() for value in (high, low, close))
                or not 0 < low <= close <= high):
            raise ValueError("Invalid paper candle")
    quotes = raw["quotes"]
    return candles, {
        int(tick): {key: value if key == "at" else Decimal(value) for key, value in q.items()}
        for tick, q in quotes.items()
    }


def run_tick(store, candles, quote, tick, now):
    if tick % 900 or not 0 <= now - tick < 900:
        raise ValueError("Tick must be the current UTC quarter-hour")
    if (not 0 <= now - quote["at"] <= 60
            or not all(quote[key].is_finite() for key in ("ask", "bid", "ask_qty", "bid_qty"))
            or not 0 < quote["bid"] <= quote["ask"]
            or min(quote["ask_qty"], quote["bid_qty"]) < 0):
        raise ValueError("A current and valid paper quote is required")
    if not candles or candles[-1][0] < tick:
        raise ValueError("Waiting for the finalized boundary candle")
    processed = 0
    for user_id in store.users_for_tick(tick):
        with store.edit(user_id) as (conn, state):
            claimed = conn.execute("""
                INSERT INTO pilot_user_ticks VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING 1
            """, (tick, user_id)).fetchone()
            if not claimed:
                continue
            evaluate(state, candles, quote, tick, now)
            settle(state, quote)
            processed += 1
    return processed
