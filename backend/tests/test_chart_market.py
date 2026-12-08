from decimal import Decimal
from unittest import TestCase
from unittest.mock import Mock, call, patch

from fastapi.testclient import TestClient

from app.chart_market import (CANDLE_URL, ChartDataError, ChartFeed, TickerCache,
                              aggregate_four_hours, fetch_chart, normalize_candles)
from app.main import create_app


class ChartMarketTests(TestCase):
    def test_normalizes_public_ohlcv_layout_and_deduplicates(self):
        row = [1796757360000, "70413646", "70413647", "70413647", "70413646", "0.00023499"]
        later = [1796757420000, "70323580", "70323579", "70323580", "70323579", "0.0012872"]
        result = normalize_candles([later, row, row], 60, 1796757500)
        self.assertEqual([item["time"] for item in result], [1796757360, 1796757420])
        self.assertEqual(result[0], dict(time=1796757360, open=Decimal(70413646), high=Decimal(70413647),
                                         low=Decimal(70413646), close=Decimal(70413647),
                                         volume=Decimal("0.00023499")))
        with self.assertRaises(ChartDataError):
            normalize_candles([row, [*row[:5], "99"]], 60, 1796757500)

    def test_aggregates_contiguous_four_hour_utc_buckets_and_omits_gaps(self):
        hourly = [dict(time=i * 3600, open=10 + i, high=20 + i, low=i, close=11 + i, volume=2)
                  for i in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13)]
        result = aggregate_four_hours(hourly, 14 * 3600 + 30)
        self.assertEqual(result, [
            dict(time=14400, open=14, high=27, low=4, close=18, volume=8),
            dict(time=43200, open=22, high=33, low=12, close=24, volume=4),
        ])

    def test_public_router_whitelists_intervals_and_never_accesses_the_account_store(self):
        store = Mock()
        app = create_app({"DATABASE_URL": "", "QUIDAX_VAULT_KEY": ""}, store)
        with TestClient(app) as browser, patch("app.chart_market.feed.get") as feed:
            feed.side_effect = lambda frame: dict(timeframe=frame, candles=[], delayed=False)
            for frame in ["1m", "5m", "15m", "1h", "4h"]:
                response = browser.get(f"/api/chart/btcngn/{frame}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"timeframe": frame, "candles": [], "delayed": False})
                self.assertEqual(response.headers["cache-control"], "public, max-age=0, s-maxage=45")
                self.assertNotIn("set-cookie", response.headers)
            self.assertEqual(browser.get("/api/chart/btcngn/2m").status_code, 422)
            self.assertEqual(browser.get("/api/chart/btcngn/1m?nonce=1").status_code, 400)
            self.assertEqual(browser.post("/api/chart/btcngn/1m").status_code, 405)
            self.assertEqual(len(feed.call_args_list), 5)
        self.assertFalse(store.mock_calls)

    def test_limits_upstream_requests_and_marks_retained_candles_delayed(self):
        feed = ChartFeed()
        data = {"delayed": False}
        with patch("app.chart_market.fetch_chart", side_effect=[data, ChartDataError(), ChartDataError()]) as fetch, \
                patch("app.chart_market.time.monotonic", return_value=100) as clock:
            self.assertIs(feed.get("1m"), data)
            self.assertIs(feed.get("1m"), data)
            clock.return_value = 145
            self.assertTrue(feed.get("1m")["delayed"])
            self.assertTrue(feed.get("1m")["delayed"])
            clock.return_value = 1001
            with self.assertRaises(ChartDataError):
                feed.get("1m")
        self.assertEqual(fetch.call_args_list, [call("1m"), call("1m"), call("1m")])

    def test_requested_intervals_and_ticker_price(self):
        with patch("app.chart_market.public_data", return_value=[]) as data, \
                patch("app.chart_market.ticker_cache.get", return_value=Decimal("70000000")):
            for frame, period in (("1m", 1), ("5m", 5), ("15m", 15), ("1h", 60), ("4h", 60)):
                chart = fetch_chart(frame)
                self.assertEqual(chart["price"], Decimal("70000000"))
                self.assertEqual(chart["price_source"], "ticker")
                data.assert_called_with(CANDLE_URL, {"period": period, "limit": 300 if frame == "4h" else 160})

    def test_public_ticker_cache_reuses_a_fresh_price(self):
        payload = {"btcngn": {"at": 1796757500 * 1000, "ticker": {"last": "70123456"}}}
        cache = TickerCache()
        with patch("app.chart_market.public_data", return_value=payload) as data, \
                patch("app.chart_market.time.time", return_value=1796757510):
            self.assertEqual(cache.get(), Decimal("70123456"))
            self.assertEqual(cache.get(), Decimal("70123456"))
            data.assert_called_once()

