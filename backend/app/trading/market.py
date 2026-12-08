"""Read-only Quidax reference market for both dashboards."""
import time

from .engine import INTERVAL, buy_conditions
from .quidax import Quidax, QuidaxConnectionError


def observe_market(store, tick, api_key):
    market = Quidax()
    market.deadline = time.monotonic() + 8
    try:
        ticker = market.market_ticker()
    except QuidaxConnectionError:
        ticker = None
    try:
        quote = market.quote()
        quote_source = "book"
    except QuidaxConnectionError:
        quote = ticker
        quote_source = "ticker" if ticker else None
    observed_at = int(time.time())
    try:
        candle_client = Quidax(api_key) if api_key else market
        candle_client.deadline = market.deadline
        candles = candle_client.candles(tick)
    except QuidaxConnectionError:
        candles = []
    conditions = buy_conditions(candles, tick)
    evaluated_at = int(time.time()) if conditions["status"] != "unavailable" else None
    observation = None
    if quote or evaluated_at is not None:
        observation = dict(tick=tick, observed_at=observed_at, last=ticker["last"] if ticker else None,
                           bid=quote["bid"] if quote else None, ask=quote["ask"] if quote else None,
                           quote_source=quote_source, **conditions)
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
    quality = {"book": "depth", "ticker": "indicative"}.get(prices.get("quote_source"), "unavailable")
    return dict(**prices, freshness=status, quote_quality=quality, condition=conditions, signal=signal,
                evaluated_at=evaluated_at, next_at=(now // INTERVAL + 1) * INTERVAL)

