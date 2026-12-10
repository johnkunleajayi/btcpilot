from contextlib import nullcontext
from decimal import Decimal as D
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import create_app
from app.security import pkce
from app.trading.engine import account, buy_conditions, detect, reset
from app.trading.live import fresh_state
from app.trading.market import dashboard_market, observe_market
from app.trading.quidax import Quidax, QuidaxConnectionError
from app.trading.scheduler import synthetic_market


class MarketTests(TestCase):
    def test_thresholds_are_from_the_same_detector_as_order_execution(self):
        candles = [(n * 60, D(100), D(100), D(100)) for n in range(60)]
        waiting = buy_conditions(candles, 3540)
        self.assertEqual((waiting["status"], waiting["high"], waiting["dip"]),
                         ("waiting_dip", D(100), D(98)))
        candles.append((3600, D(100), D(97), D(100)))
        dip = buy_conditions(candles, 3600)
        self.assertEqual((dip["status"], dip["dip"], dip["rebound"]),
                         ("waiting_rebound", D(98), D("97.485")))
        self.assertIsNone(detect(candles, 3600))
        candles.append((3660, D(98), D(97), D("97.485")))
        recovery = buy_conditions(candles, 3660)
        self.assertEqual(recovery["status"], "opportunity")
        self.assertEqual(recovery["event"], "3540:3600:3660")
        self.assertEqual(recovery["event"], detect(candles, 3660))
        self.assertEqual(buy_conditions(candles, 3720)["status"], "unavailable")

    @patch("app.trading.market.Quidax")
    @patch("app.trading.market.time.time", return_value=4510)
    def test_observer_uses_only_reads_and_keeps_prices_without_candles(self, _time, provider):
        store = Mock()
        client = provider.return_value
        client.quote.return_value = dict(bid=D(72), ask=D(74))
        client.market_ticker.return_value = dict(last=D(73), bid=D(71), ask=D(75))
        client.candles.return_value, _ = synthetic_market(4500, 4500)
        observe_market(store, 4500, "mock-market-key")
        tick, snapshot, evaluated_at = store.save_market.call_args.args
        self.assertEqual((tick, snapshot["last"], snapshot["status"], evaluated_at),
                         (4500, D(73), "opportunity", 4510))
        client.candles.side_effect = QuidaxConnectionError("Unavailable")
        client.quote.side_effect = QuidaxConnectionError("Insufficient depth")
        observe_market(store, 4500, "mock-market-key")
        _, snapshot, evaluated_at = store.save_market.call_args.args
        self.assertEqual(snapshot["status"], "unavailable")
        self.assertEqual((snapshot["bid"], snapshot["ask"], snapshot["quote_source"]),
                         (D(71), D(75), "ticker"))
        self.assertIsNone(evaluated_at)
        client.submit.assert_not_called()

    def test_freshness_and_used_or_paused_signal(self):
        state = account()
        snapshot = dict(tick=4500, observed_at=4510, last=D(73), bid=D(72), ask=D(74),
                        high=D(75), dip=D("73.50"), rebound=D(74), status="opportunity", event="event")
        record = (4500, snapshot, 4511)
        self.assertEqual(dashboard_market(record, state, can_buy=False, now=4515)["signal"], "paused")
        state["events"]["event"] = "intent"
        self.assertEqual(dashboard_market(record, state, can_buy=True, now=4515)["signal"], "used")
        stale = dashboard_market(record, state, can_buy=True, now=5410)
        self.assertEqual((stale["freshness"], stale["signal"], stale["bid"], stale["next_at"]),
                         ("stale", "unavailable", D(72), 6300))
        failed = dashboard_market((5400, snapshot, 4511), state, can_buy=True, now=4515)
        self.assertEqual(failed["freshness"], "stale")

    def test_dashboard_serves_the_same_snapshot_in_both_modes_without_evaluating(self):
        db = Mock()
        user = uuid4()
        db.identify.return_value = user
        db.limited.return_value = False
        paper = account()
        db.read.return_value = (paper, {"id": user})
        live = fresh_state()
        live["cash"] = D(15000)
        reset(live, D(15000), "allocation")
        live["slots"][0].update(qty=D("0.00007992"), cost=D(5000), holding="fixture")
        snapshot = dict(tick=4500, observed_at=4510, last=D(72000000), bid=D(73000000),
                        ask=D(74000000), high=None, dip=None, rebound=None,
                        status="unavailable", event=None)
        db.read_market.return_value = (4500, snapshot, None)
        client = TestClient(create_app({"QUIDAX_VAULT_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}, db))
        client.cookies.set("pilot_session", "session")
        with patch("app.main.time.time", return_value=4515), \
                patch("app.main.LiveService.get", return_value=(True, live)), \
                patch("app.main.LiveService.edit", return_value=nullcontext({"state": live})), \
                patch("app.main.observe_market") as observer:
            paper_response = client.get("/api/dashboard").json()
            live_response = client.get("/api/dashboard?mode=live").json()
            preview = client.post("/api/live/action/preview", headers={"X-CSRF-Token": pkce("session")},
                                  json={"slot": live["slots"][0]["id"], "holding": "fixture",
                                        "price": "73000000"}).json()
        self.assertEqual(paper_response["market"], live_response["market"])
        self.assertEqual(live_response["market"]["bid"], "73000000")
        live_slot = live_response["slots"][0]
        basis = D(5000) * D("0.00007007") / D("0.00007992")
        self.assertEqual(D(live_slot["disposed_cost"]), basis)
        self.assertEqual(D(live_slot["market_profit"]), D(5110) - basis)
        self.assertEqual(D(live_slot["market_return"]), (D(5110) - basis) * 100 / basis)
        self.assertEqual(D(preview["profit"]), D(live_slot["market_profit"]))
        self.assertEqual(D(preview["percent"]), D(live_slot["market_return"]))
        self.assertIsNone(live_response["slots"][1]["sell_target"])
        observer.assert_not_called()

    def test_depth_requires_fresh_two_sided_levels_and_never_reads_ticker(self):
        client = Quidax()
        now = 1796758000
        payload = {"timestamp": (now - 5) * 1000, "bids": [[72, D("0.02")], [71, 1]],
                   "asks": [[74, D("0.03")], [75, 1]]}
        with patch("app.trading.quidax.time.time", return_value=now), \
                patch.object(client, "request", return_value=payload) as request:
            quote = client.quote()
            self.assertEqual((quote["bid"], quote["ask"], quote["bid_qty"]), (72, 74, D("0.02")))
            request.assert_called_once_with("/markets/btcngn/depth")
            for bad, reason in [
                ({"timestamp": (now - 61) * 1000}, "stale"),
                ({"bids": []}, "insufficient depth"),
                ({"asks": [[70, 1]]}, "crossed"),
            ]:
                request.return_value = {**payload, **bad}
                with self.assertRaisesRegex(QuidaxConnectionError, reason):
                    client.quote()

    def test_public_candles_use_millisecond_open_close_high_low_and_are_sorted(self):
        start = 1796757360
        rows = [
            [(start + 60) * 1000, "70323580", "70323579", "70323580", "70323579", "0.0012872"],
            [start * 1000, "70413646", "70413647", "70413647", "70413646", "0.00023499"],
        ]
        with patch.object(Quidax, "request", return_value=rows) as request:
            result = Quidax().candles(start + 60)
            request.assert_called_once_with("/markets/btcngn/k", params={"period": 1, "limit": 180})
        self.assertEqual(result, [(start + 60, D(70413647), D(70413646), D(70413647))])

    def test_authenticated_candle_cursor_and_public_fallback(self):
        tick = 1796757420
        start = tick - 60
        client = Quidax("test-market-key")
        with patch.object(client, "request", side_effect=[
            [{"id": "trade-1"}], {"k": [[start, 73, 74, 72, 73]]},
        ]) as request:
            self.assertEqual(client.candles(tick), [(tick, D(74), D(72), D(73))])
            self.assertEqual(request.call_args.args[0], "/markets/btcngn/k_with_pending_trades/trade-1")
        with patch.object(client, "request", side_effect=[
            QuidaxConnectionError("denied"), [[start * 1000, 73, 73, 74, 72]],
        ]) as request:
            self.assertEqual(client.candles(tick), [(tick, D(74), D(72), D(73))])
            self.assertEqual(request.call_args.args[0], "/markets/btcngn/k")

    @patch("app.trading.quidax.requests.get")
    def test_ticker_reads_documented_market_route_with_public_payload(self, get):
        get.return_value = Mock(status_code=200, **{"json.return_value": {
            "status": "success", "data": {"btcngn": {"ticker": {"last": D("70102305.0"), "buy": 70071403, "sell": 70404032}}},
        }})
        self.assertEqual(Quidax().market_ticker(),
                         dict(last=D("70102305.0"), bid=D(70071403), ask=D(70404032)))
        self.assertTrue(get.call_args.args[0].endswith("/markets/tickers/btcngn"))
        self.assertNotIn("Authorization", get.call_args.kwargs["headers"])

