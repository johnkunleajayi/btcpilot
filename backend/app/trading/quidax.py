"""Quidax spot transport. Never retries exchange writes."""
import re
import time
from decimal import Decimal, InvalidOperation

import requests

BASE = "https://openapi.quidax.io/exchange-open-api/api/v1"
QUOTE_MAX_AGE = 60


def fresh_quote(quote, now):
    at = quote.get("at")
    return at is not None and 0 <= now - at <= QUOTE_MAX_AGE
ORDER_STATES = ("wait", "partial_active", "pending_cancel", "done", "cancel",
                "partially_filled_before_cancelled", "expired")


class QuidaxConnectionError(RuntimeError):
    """An error safe to show without disclosing exchange payloads."""


def decimal(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise QuidaxConnectionError("Quidax returned an invalid amount")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise QuidaxConnectionError("Quidax returned an invalid amount") from None
    if not result.is_finite() or not 0 <= result <= 10**18:
        raise QuidaxConnectionError("Quidax returned an invalid amount")
    return result


def identifier(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise QuidaxConnectionError("Quidax returned an invalid identifier")
    key = str(value)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
        raise QuidaxConnectionError("Quidax returned an invalid identifier")
    return key


class Quidax:
    def __init__(self, api_key=None):
        self.headers = {"Accept": "application/json"}
        self.deadline = None
        if api_key is None:
            return
        if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,2048}", api_key):
            raise QuidaxConnectionError("Invalid Quidax credential format")
        self.headers["Authorization"] = f"Bearer {api_key}"

    def request(self, path, *, params=None, order=None):
        timeout = (3, 5)
        if self.deadline is not None:
            remaining = self.deadline - time.monotonic()
            if remaining < 1:
                raise QuidaxConnectionError("Live schedule time budget exhausted")
            timeout = (min(3, remaining / 2), min(5, remaining / 2))
        kwargs = dict(headers=self.headers, timeout=timeout, allow_redirects=False)
        wallet = path.startswith("/users/me/wallets/")
        try:
            if order is not None:
                response = requests.post(BASE + path, json=order, **kwargs)
            else:
                if params is not None:
                    kwargs["params"] = params
                response = requests.get(BASE + path, **kwargs)
        except requests.Timeout:
            raise QuidaxConnectionError("Quidax wallet request timed out" if wallet else
                                        "Quidax request timed out") from None
        except requests.RequestException:
            raise QuidaxConnectionError("Quidax connection failed") from None
        if response.status_code in (401, 403):
            raise QuidaxConnectionError("Quidax denied access")
        if response.status_code == 429:
            raise QuidaxConnectionError("Quidax rate limited the request")
        if response.status_code != 200:
            raise QuidaxConnectionError("Quidax did not confirm the request")
        try:
            payload = response.json(parse_float=Decimal)
        except ValueError:
            raise QuidaxConnectionError("Quidax returned an invalid wallet response" if wallet else
                                        "Quidax returned invalid JSON") from None
        if not isinstance(payload, dict) or payload.get("status") != "success" or "data" not in payload:
            raise QuidaxConnectionError("Quidax did not confirm the request")
        return payload["data"]

    def wallets(self):
        result = {}
        for currency in ("btc", "ngn"):
            data = self.request(f"/users/me/wallets/{currency}")
            if not isinstance(data, dict) or data.get("currency") != currency:
                raise QuidaxConnectionError("Quidax returned an unexpected wallet")
            result[currency] = data
        return result

    def snapshot(self):
        result = {}
        owner = None
        for currency, wallet in self.wallets().items():
            account = wallet.get("user")
            current = identifier(account.get("id") if isinstance(account, dict) else None)
            if owner is not None and owner != current:
                raise QuidaxConnectionError("Quidax wallets belong to different accounts")
            owner = current
            result[currency] = {"balance": decimal(wallet.get("balance")),
                                "locked": decimal(wallet.get("locked"))}
        return owner, result

    def submit(self, order):
        data = self.request("/users/me/orders", order={
            "market": "btcngn", "side": order["side"], "ord_type": "limit",
            "price": format(order["limit"], "f"), "volume": format(order["qty"], "f"),
        })
        return identifier(data.get("id") if isinstance(data, dict) else None)

    def order(self, order_id):
        data = self.request(f"/users/me/orders/{identifier(order_id)}")
        if not isinstance(data, dict) or identifier(data.get("id")) != order_id:
            raise QuidaxConnectionError("Quidax returned an unexpected order")
        return data

    def history(self):
        records = {}
        for state in ORDER_STATES:
            rows = self.request("/users/me/orders", params={
                "market": "btcngn", "state": state, "order_by": "desc",
            })
            if not isinstance(rows, list):
                raise QuidaxConnectionError("Quidax returned invalid order history")
            for row in rows:
                key = identifier(row.get("id") if isinstance(row, dict) else None)
                records[key] = row
        return records

    def quote(self):
        data = self.request("/markets/btcngn/depth")
        at = data.get("timestamp") if isinstance(data, dict) else None
        if type(at) is not int:
            raise QuidaxConnectionError("Quidax depth timestamp is unavailable")
        quote = {"at": at / 1000}
        if not fresh_quote(quote, time.time()):
            raise QuidaxConnectionError("Quidax depth is stale")
        for book, side, choose in (("bids", "bid", max), ("asks", "ask", min)):
            rows = data.get(book)
            if not isinstance(rows, list):
                raise QuidaxConnectionError("Quidax depth is unavailable")
            levels = {}
            for row in rows:
                if not isinstance(row, list) or len(row) != 2:
                    raise QuidaxConnectionError("Quidax returned an invalid depth level")
                price, qty = map(decimal, row)
                if price and qty:
                    levels[price] = levels.get(price, Decimal(0)) + qty
            if not levels:
                raise QuidaxConnectionError("Quidax order book has insufficient depth")
            price = choose(levels)
            quote[side], quote[side + "_qty"] = price, levels[price]
        if quote["bid"] > quote["ask"]:
            raise QuidaxConnectionError("Quidax order book is crossed")
        return quote

    def market_ticker(self):
        data = self.request("/markets/tickers/btcngn")
        try:
            ticker = data["btcngn"]["ticker"]
            last = decimal(ticker["last"])
        except (KeyError, TypeError):
            raise QuidaxConnectionError("Quidax ticker is unavailable") from None
        if not last:
            raise QuidaxConnectionError("Quidax ticker is unavailable")
        bid = ask = None
        try:
            buy, sell = decimal(ticker.get("buy")), decimal(ticker.get("sell"))
            if 0 < buy <= sell:
                bid, ask = buy, sell
        except QuidaxConnectionError:
            pass
        return dict(last=last, bid=bid, ask=ask)

    def candles(self, tick):
        if "Authorization" in self.headers:
            try:
                candles = self.authenticated_candles(tick)
                if candles and candles[-1][0] == tick:
                    return candles
            except QuidaxConnectionError:
                pass
        rows = self.request("/markets/btcngn/k", params={"period": 1, "limit": 180})
        return self.parse_candles(rows, tick, close_index=2, high_index=3, low_index=4)

    def authenticated_candles(self, tick):
        trades = self.request("/trades/btcngn")
        if not isinstance(trades, list) or not trades or not isinstance(trades[0], dict):
            raise QuidaxConnectionError("Quidax recent trade cursor is unavailable")
        cursor = identifier(trades[0].get("id"))
        data = self.request(f"/markets/btcngn/k_with_pending_trades/{cursor}", params={
            "period": 1, "limit": 180, "timestamp": tick - 10800,
        })
        return self.parse_candles(data.get("k") if isinstance(data, dict) else None, tick)

    @staticmethod
    def parse_candles(rows, tick, *, high_index=2, low_index=3, close_index=4):
        if not isinstance(rows, list):
            raise QuidaxConnectionError("Quidax candle response is unsupported")
        candles = {}
        for row in rows:
            if not isinstance(row, list) or len(row) < 5 or type(row[0]) is not int:
                raise QuidaxConnectionError("Quidax returned an invalid candle")
            opened = row[0]
            if opened >= 10**12 and opened % 1000 == 0:
                opened //= 1000
            if opened < 0 or opened % 60 or opened >= 10**12:
                raise QuidaxConnectionError("Quidax returned an invalid candle timestamp")
            close_time = opened + 60
            if close_time > tick:
                continue
            opening, high, low, close = (
                decimal(row[index]) for index in (1, high_index, low_index, close_index)
            )
            if close_time in candles or not 0 < low <= min(opening, close) <= max(opening, close) <= high:
                raise QuidaxConnectionError("Quidax returned inconsistent candles")
            candles[close_time] = (close_time, high, low, close)
        return [candles[at] for at in sorted(candles)]


def verify_wallet_access(api_key: str) -> None:
    """Read access alone does not establish trading scope."""
    Quidax(api_key).wallets()
