"""Public Quidax candles for visualization, independent of trading state."""
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from threading import Lock
from typing import Literal

import requests
from fastapi import APIRouter, HTTPException, Request, Response

Timeframe = Literal["1m", "5m", "15m", "1h", "4h"]
PERIODS = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "4h": 240}
CANDLE_URL = "https://openapi.quidax.io/exchange-open-api/api/v1/markets/btcngn/k"
TICKER_URL = "https://openapi.quidax.io/exchange-open-api/api/v1/markets/tickers/btcngn"
CACHE_SECONDS = 45
RETRY_SECONDS = 15
MAX_STALE_SECONDS = 900
HOUR = 3600


class ChartDataError(ValueError):
    pass


def normalize_candles(rows, period, now):
    """Quidax public rows use timestamp, open, close, high, low, volume."""
    if not isinstance(rows, list):
        raise ChartDataError("Invalid candle list")
    candles = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 6 or type(row[0]) is not int:
            raise ChartDataError("Invalid candle")
        timestamp = row[0]
        if timestamp >= 10**12 and timestamp % 1000 == 0:
            timestamp //= 1000
        if not 0 < timestamp <= now or timestamp % period:
            raise ChartDataError("Invalid candle timestamp")
        try:
            opening, close, high, low, volume = (Decimal(str(value)) for value in row[1:6])
        except InvalidOperation:
            raise ChartDataError("Invalid candle amount") from None
        if (not all(x.is_finite() and 0 <= x <= 10**18 for x in (opening, close, high, low, volume))
                or not 0 < low <= min(opening, close) <= max(opening, close) <= high):
            raise ChartDataError("Invalid candle range")
        candle = dict(time=timestamp, open=opening, high=high, low=low, close=close, volume=volume)
        if timestamp in candles and candles[timestamp] != candle:
            raise ChartDataError("Conflicting candles")
        candles[timestamp] = candle
    return [candles[timestamp] for timestamp in sorted(candles)]


def aggregate_four_hours(hourly, now):
    buckets = defaultdict(list)
    for candle in hourly:
        start = candle["time"] // (4 * HOUR) * (4 * HOUR)
        buckets[start].append(candle)
    result = []
    current_bucket = now // (4 * HOUR) * (4 * HOUR)
    for start, group in buckets.items():
        # The current bucket can use consecutive reported hours even if the
        # exchange has not published the newest in-progress hour yet.
        end = group[-1]["time"] + HOUR if start == current_bucket else start + 4 * HOUR
        if [row["time"] for row in group] != list(range(start, end, HOUR)):
            continue
        result.append(dict(time=start, open=group[0]["open"], close=group[-1]["close"],
                           high=max(row["high"] for row in group), low=min(row["low"] for row in group),
                           volume=sum(row["volume"] for row in group)))
    return result


def public_data(url, params=None):
    try:
        response = requests.get(url, params=params, headers={"Accept": "application/json"},
                                timeout=(2, 4), allow_redirects=False)
        if response.status_code != 200:
            raise ChartDataError("Market feed unavailable")
        payload = response.json(parse_float=Decimal)
    except (requests.RequestException, ValueError):
        raise ChartDataError("Market feed unavailable") from None
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise ChartDataError("Market feed unavailable")

    return payload.get("data")


class TickerCache:
    def __init__(self):
        self.lock = Lock()
        self.next_fetch = 0
        self.price = None

    def get(self):
        with self.lock:
            if time.monotonic() >= self.next_fetch:
                self.price = None
                try:
                    ticker = public_data(TICKER_URL)["btcngn"]
                    at = ticker["at"]
                    last = Decimal(str(ticker["ticker"]["last"]))
                    if (type(at) is int and 0 <= time.time() - at / 1000 <= 120
                            and last.is_finite() and 0 < last <= 10**18):
                        self.price = last
                except (ChartDataError, KeyError, TypeError, InvalidOperation):
                    pass
                self.next_fetch = time.monotonic() + CACHE_SECONDS
            return self.price


ticker_cache = TickerCache()


def fetch_chart(timeframe):
    period = PERIODS[timeframe]
    source_period = 60 if timeframe == "4h" else period
    rows = public_data(CANDLE_URL, {"period": source_period, "limit": 300 if timeframe == "4h" else 160})
    now = int(time.time())
    hourly_or_native = normalize_candles(rows, source_period * 60, now)
    candles = aggregate_four_hours(hourly_or_native, now) if timeframe == "4h" else hourly_or_native
    latest = hourly_or_native[-1] if hourly_or_native else None
    latest_time = latest["time"] if latest else None
    price = ticker_cache.get()
    return dict(timeframe=timeframe, candles=candles, price_source="ticker" if price is not None else "candle",
                price=price if price is not None else latest["close"] if latest else None,
                latest_time=latest_time, fetched_at=now,
                delayed=latest_time is not None and now - latest_time >= source_period * 120)


class ChartFeed:
    def __init__(self):
        self.locks = {frame: Lock() for frame in PERIODS}
        self.snapshots = {}
        self.retry_after = {}

    def get(self, timeframe):
        with self.locks[timeframe]:
            now = time.monotonic()
            cached = self.snapshots.get(timeframe)
            if cached and now - cached[0] < CACHE_SECONDS:
                return cached[1]
            if now >= self.retry_after.get(timeframe, 0):
                try:
                    result = fetch_chart(timeframe)
                except ChartDataError:
                    self.retry_after[timeframe] = time.monotonic() + RETRY_SECONDS
                else:
                    self.snapshots[timeframe] = (time.monotonic(), result)
                    return result
            if cached and now - cached[0] <= MAX_STALE_SECONDS:
                return {**cached[1], "delayed": True}
            raise ChartDataError("Market feed unavailable")


chart_router = APIRouter()
feed = ChartFeed()


@chart_router.get("/api/chart/btcngn/{timeframe}")
def market_chart(timeframe: Timeframe, request: Request, response: Response):
    if request.query_params:
        raise HTTPException(400, "Chart data does not accept query parameters")
    try:
        chart = feed.get(timeframe)
    except ChartDataError:
        raise HTTPException(502, "Quidax chart data is unavailable") from None
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=45" if not chart["delayed"] else "no-store"
    return chart

