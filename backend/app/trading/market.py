"""Read-only Quidax reference market for both dashboards."""
import time

from .engine import INTERVAL, buy_conditions
from .quidax import Quidax, QuidaxConnectionError


def observe_market(store, tick, api_key):
    observation = None
    evaluated_at = None
    try:
        client = Quidax(api_key or None)
        client.deadline = time.monotonic() + 8
        ticker = client.market_ticker()
        quote = ticker
        quote_source = "ticker"
        try:
            quote = client.quote()
            quote_source = "book"
        except QuidaxConnectionError:
            pass  # A partial public book cannot supply executable depth.
        observed_at = int(time.time())
        try:
            candles = client.candles(tick) if api_key else []
        except QuidaxConnectionError:
            candles = []
        conditions = buy_conditions(candles, tick)
        if conditions["status"] != "unavailable":
            evaluated_at = int(time.time())
        observation = dict(tick=tick, observed_at=observed_at, last=ticker["last"],
                           bid=quote["bid"], ask=quote["ask"], quote_source=quote_source, **conditions)
    except QuidaxConnectionError:
        pass  # Retain the prior snapshot and flag the failed attempt.
    store.save_market(tick, observation, evaluated_at)


def dashboard_market(record, state, *, can_buy, now):
    attempted, observation, evaluated_at = record or (None, None, None)
    status = "unavailable"
    if observation:
        if attempted != observation["tick"] or now - observation["observed_at"] >= INTERVAL:
            status = "stale"
        else:
            status = "fresh"
    conditions = observation["status"] if status == "fresh" else "unavailable"
    signal = ("paused" if not can_buy else "used"
              if conditions == "opportunity" and observation["event"] in state["events"]
              else conditions)
    prices = {
        key: observation.get(key) for key in
        ("last", "bid", "ask", "high", "dip", "rebound", "observed_at", "quote_source")
    } if observation else {}
    return dict(**prices, freshness=status, condition=conditions, signal=signal,
                evaluated_at=evaluated_at, next_at=(now // INTERVAL + 1) * INTERVAL)

