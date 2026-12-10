import base64
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import create_app
from app.security import CredentialVault, pkce
from app.trading.engine import D, LOT
from app.trading.live import (buy_ceiling, buy_reservation, fresh_state, live_reset, pending, plan_order,
                              reconcile, retained, sale_terms, target, update_wallet)
from app.trading.live_service import LiveService
from app.trading.quidax import Quidax, QuidaxConnectionError
from app.trading.scheduler import synthetic_market

TICK = 4500
WALLET = {"ngn": {"balance": D(20000), "locked": D(0)},
          "btc": {"balance": D("1.0"), "locked": D(0)}}


class MemoryLiveService(LiveService):
    """Test transaction commits and account isolation without opening Neon."""
    def __init__(self, client, enabled=True):
        super().__init__(Mock(), CredentialVault(base64.b64encode(bytes(32)).decode()),
                         enabled, client_factory=lambda _: client)
        self.rows = {}

    @contextmanager
    def edit(self, user):
        row = deepcopy(self.rows.get(user, dict(state=fresh_state(), owner=None,
                                                encrypted=None, tick=None)))
        yield row
        self.rows[user] = row


def leg(unit, amount):
    return {"unit": unit, "amount": str(amount)}


def buy_fill(order_id, *, status="done", qty="0.00006", fee="0.00000006"):
    return dict(id=order_id, market={"id": "btcngn"}, side="buy", status=status,
                executed_volume=leg("BTC", qty), trades=[dict(
                    id="buy-fill", market={"id": "btcngn"}, volume=leg("BTC", qty),
                    price=leg("NGN", 73000000), total=leg("NGN", D(qty) * 73000000),
                    fee=leg("BTC", fee))])


class LiveTests(TestCase):
    def setUp(self):
        self.user = uuid4()
        self.client = Mock()
        self.candles, self.quote = synthetic_market(TICK, TICK)
        self.client.snapshot.return_value = ("quidax-account", WALLET)
        self.client.candles.return_value = self.candles
        self.client.quote.return_value = self.quote
        self.service = MemoryLiveService(self.client)
        self.service.credential(self.user, "connect", "mock-key")
        self.service.action(self.user, "reset", SimpleNamespace(allocation="15000.01", reset_id="one"))

    def enable(self, side, enabled=True):
        self.service.action(self.user, side, SimpleNamespace(enable=enabled))

    def state(self):
        return self.service.rows[self.user]["state"]

    def test_credentials_are_encrypted_and_actions_are_user_local(self):
        other = uuid4()
        self.client.snapshot.return_value = ("other-quidax-account", WALLET)
        self.service.credential(other, "connect", "another-key")
        encrypted = self.service.rows[self.user]["encrypted"]
        self.assertNotIn(b"mock-key", encrypted)
        self.assertEqual(self.service.vault.open(self.user, encrypted), "mock-key")
        self.assertFalse(self.state()["buy"])
        self.assertFalse(self.state()["sell"])
        self.enable("buy")
        self.enable("sell")
        self.enable("buy", False)
        self.assertTrue(self.state()["sell"])
        self.assertFalse(self.service.rows[other]["state"]["sell"])
        self.assertEqual([s["budget"] for s in self.state()["slots"]],
                         [D("5000.01"), D(5000), D(5000)])
        self.service.credential(self.user, "disconnect", "")
        self.assertIsNone(self.service.rows[self.user]["encrypted"])
        self.assertEqual(self.service.vault.open(other, self.service.rows[other]["encrypted"]),
                         "another-key")

    @patch("app.trading.live_service.time.time", return_value=TICK)
    def test_disabled_execution_cannot_start_or_submit(self, _time):
        self.service.enabled = False
        with self.assertRaisesRegex(ValueError, "enabled"):
            self.enable("buy")
        self.service.run_account(self.user, TICK)
        self.client.submit.assert_not_called()

    @patch("app.trading.live_service.time.time", return_value=TICK)
    def test_live_never_submits_with_missing_depth_or_a_stale_quote(self, _time):
        self.enable("buy")
        self.enable("sell")
        self.client.quote.side_effect = QuidaxConnectionError("Quidax depth is unavailable")
        self.service.run_account(self.user, TICK)
        self.client.submit.assert_not_called()
        self.client.market_ticker.assert_not_called()
        self.assertIsNone(self.state()["error"])
        self.assertIn("depth", self.state()["market_error"])
        later = TICK + 14400
        self.client.quote.side_effect = None
        self.client.candles.return_value, quote = synthetic_market(later, later)
        self.client.quote.return_value = {**quote, "at": later - 61}
        with patch("app.trading.live_service.time.time", return_value=later):
            self.service.run_account(self.user, later)
        self.client.submit.assert_not_called()

    def test_intent_commits_before_submit_and_timeout_never_repeats(self):
        self.enable("buy")

        def lost_response(order):
            self.assertEqual(self.state()["orders"][order["id"]]["status"], "unknown")
            self.assertEqual(order["wallet_before"], WALLET)
            raise QuidaxConnectionError("timeout")

        self.client.submit.side_effect = lost_response
        self.client.history.side_effect = lambda: {
            "manual-order": {"market": {"id": "btcngn"}, "side": "buy",
                             "created_at": "1970-01-01T01:15:30Z",
                             "origin_volume": leg("BTC", pending(self.state())[0]["qty"]),
                             "price": leg("NGN", pending(self.state())[0]["limit"])},
        }
        with patch("app.trading.live_service.time.time", return_value=TICK):
            self.assertEqual(self.service.run_account(self.user, TICK), 1)
            self.assertEqual(self.service.run_account(self.user, TICK), 0)
        with patch("app.trading.live_service.time.time", return_value=TICK + 900):
            self.service.run_account(self.user, TICK + 900)
        self.client.submit.assert_called_once()
        order = pending(self.state())[0]
        self.assertIsNone(order["exchange_id"])
        self.assertEqual(order["history_candidates"], 1)
        self.assertFalse(self.state()["slots"][0]["qty"])

    def test_automated_buy_partial_fill_fee_sale_and_recycled_position(self):
        self.enable("buy")
        self.client.submit.return_value = "buy-123"
        with patch("app.trading.live_service.time.time", return_value=TICK):
            self.service.run_account(self.user, TICK)
        state = self.state()
        order = pending(state)[0]
        partial = buy_fill("buy-123", status="partial_active", qty="0.00003", fee="0.00000003")
        reconcile(state, order, partial)
        reconcile(state, order, partial)
        self.assertEqual(order["status"], "partial")
        self.assertEqual(state["slots"][0]["qty"], D("0.00002997"))
        terminal = buy_fill("buy-123", status="partially_filled_before_cancelled",
                            qty="0.00003", fee="0.00000003")
        reconcile(state, order, terminal)
        self.assertFalse(pending(state))
        self.assertEqual(state["slots"][0]["cost"], D(2190))
        state.update(buy=False, sell=True)
        qty, limit = target(state["slots"][0])
        self.assertGreaterEqual(qty * limit, sale_terms(state["slots"][0]).basis * D("1.02"))
        self.client.quote.return_value = dict(at=TICK + 900, bid=limit, bid_qty=D(1),
                                            ask=limit + 1, ask_qty=D(1))
        self.client.submit.return_value = "sell-123"
        with patch("app.trading.live_service.time.time", return_value=TICK + 900):
            self.service.run_account(self.user, TICK + 900)
        state = self.state()
        sale = pending(state)[0]
        self.assertEqual(sale["qty"], D("0.00002"))
        gross = qty * limit
        reconcile(state, sale, dict(id="sell-123", market={"id": "btcngn"}, side="sell",
                    status="done", executed_volume=leg("BTC", qty), trades=[dict(
                        id="sell-fill", market={"id": "btcngn"}, volume=leg("BTC", qty),
                        price=leg("NGN", limit), total=leg("NGN", gross),
                        fee=leg("NGN", gross * D("0.001")))]))
        self.assertEqual(state["slots"][0]["qty"], 0)
        self.assertEqual(sale["fills"]["sell-fill"]["fee_source"], "reported")
        self.assertEqual(retained(state, state["slots"][0])[0], D("0.00000997"))
        self.assertAlmostEqual(state["slots"][0]["realized"],
                               gross * D(".999") - D(2190) * qty / D(".00002997"), places=18)
        state.update(buy=True, sell=False)
        candles, quote = synthetic_market(TICK + 14400, TICK + 14400)
        next_order = plan_order(state, candles, quote, TICK + 14400)
        self.assertEqual(state["orders"][next_order]["slot"], state["slots"][0]["id"])

    def test_missing_order_linked_fills_stays_unresolved_despite_wallet_increase(self):
        state = self.state()
        state["buy"] = True
        order = state["orders"][plan_order(state, self.candles, self.quote, TICK)]
        order["exchange_id"] = "buy-123"
        changed = deepcopy(WALLET)
        changed["btc"]["balance"] += 1
        update_wallet(state, changed, TICK)
        data = buy_fill("buy-123")
        del data["trades"]
        data["avg_price"] = leg("NGN", 73000000)
        with self.assertRaisesRegex(QuidaxConnectionError, "cannot be attributed"):
            reconcile(state, order, data)
        self.assertIsNone(plan_order(state, self.candles, self.quote, TICK + 14400))
        self.assertEqual(state["slots"][0]["qty"], 0)
        self.assertIn(order, pending(state))

    def test_three_buy_intents_respect_inclusive_budget_at_lot_boundary(self):
        state = self.state()
        live_reset(state, D(15000), "exact")
        state["buy"] = True
        reserved = D(0)
        for index in range(3):
            tick = TICK + index * 14400
            candles, quote = synthetic_market(tick, tick)
            quote["ask"] = D(50000000)
            order = state["orders"][plan_order(state, candles, quote, tick)]
            self.assertEqual(order["slot"], state["slots"][index]["id"])
            self.assertEqual(order["total_budget"], D(5000))
            self.assertLessEqual(buy_reservation(order), D(5000))
            self.assertGreater(buy_ceiling(order["qty"] + LOT, order["limit"]), D(5000))
            reserved += buy_reservation(order)
            state["slots"][index]["qty"] = order["qty"]
            order["status"] = "filled"
        self.assertLessEqual(reserved, D(15000))

    def test_scheduled_wallet_partial_replay_restart_completion_and_sale(self):
        self.enable("buy")
        self.client.submit.return_value = "buy-123"
        with patch("app.trading.live_service.time.time", return_value=TICK):
            self.service.run_account(self.user, TICK)
        order = pending(self.state())[0]
        self.assertEqual(order["wallet_before"], WALLET)
        self.assertEqual(order["submitted_at"], TICK)
        gross = D("0.00003")
        price = D(73000000)
        partial = dict(id="buy-123", market="btcngn", side="buy", status="wait",
                       executed_volume=leg("BTC", gross), avg_price=leg("NGN", price))
        self.client.order.return_value = partial

        def settle_wallet(qty, locked=D(0)):
            wallet = deepcopy(WALLET)
            wallet["btc"]["balance"] += qty * D(".999")
            wallet["ngn"]["balance"] -= qty * price
            wallet["ngn"]["locked"] = locked
            self.client.snapshot.return_value = ("quidax-account", wallet)

        settle_wallet(gross, D(2190))
        with patch("app.trading.live_service.time.time", return_value=TICK + 900):
            self.service.run_account(self.user, TICK + 900)
        self.assertEqual(self.state()["slots"][0]["qty"], D(".00002997"))
        self.assertEqual(self.state()["slots"][0]["cost"], D(2190))
        self.assertEqual(pending(self.state())[0]["status"], "partial")

        restarted = MemoryLiveService(self.client)
        restarted.rows = deepcopy(self.service.rows)
        self.service = restarted
        with patch("app.trading.live_service.time.time", return_value=TICK + 1800):
            self.service.run_account(self.user, TICK + 1800)
        self.assertEqual(self.state()["slots"][0]["qty"], D(".00002997"))
        self.assertEqual(self.state()["slots"][0]["cost"], D(2190))
        self.client.submit.assert_called_once()

        self.enable("sell")
        settle_wallet(gross * 2)
        self.client.order.return_value = {**partial, "status": "done", "executed_volume": leg("BTC", gross * 2)}
        expected_qty = D(".00005994")
        expected_cost = D(4380)
        sell_qty, limit = target({**self.state()["slots"][0], "qty": expected_qty, "cost": expected_cost})
        self.client.quote.return_value = dict(at=TICK + 2700, bid=limit, bid_qty=D(1),
                                             ask=limit + 1, ask_qty=D(1))
        self.client.submit.return_value = "sell-123"
        with patch("app.trading.live_service.time.time", return_value=TICK + 2700):
            self.service.run_account(self.user, TICK + 2700)
        slot = self.state()["slots"][0]
        self.assertEqual(slot["qty"], expected_qty)
        self.assertEqual(slot["cost"], expected_cost)
        self.assertGreaterEqual(sell_qty * limit, sale_terms(slot).basis * D("1.02"))
        sale = pending(self.state())[0]
        self.assertEqual((sale["side"], sale["qty"], sale["exchange_id"]), ("sell", sell_qty, "sell-123"))
        self.assertLess(sell_qty * D("1.001"), expected_qty)

    def test_legacy_incident_wallet_deltas_require_matching_exchange_execution(self):
        state = self.state()
        state["buy"] = True
        baseline = deepcopy(WALLET)
        baseline["btc"]["balance"] = D(".0000534870")
        baseline["ngn"]["balance"] = D("18734.91")
        update_wallet(state, baseline, TICK)
        order = state["orders"][plan_order(state, self.candles, {**self.quote, "ask": D(74038037)}, TICK)]
        order.update(status="submitted", exchange_id="incident")
        del order["wallet_exclusive"], order["total_budget"]
        payload = dict(id="incident", market="btcngn", side="buy", status="wait",
                       executed_volume=leg("BTC", ".00006"), avg_price=leg("NGN", 74038037))

        current = deepcopy(baseline)
        current["ngn"]["locked"] = D("4442.28")
        update_wallet(state, current, TICK + 900)
        with self.assertRaisesRegex(QuidaxConnectionError, "cannot be attributed"):
            reconcile(state, order, payload)
        self.assertEqual(buy_reservation(order), D("4442.28222"))

        current["ngn"].update(balance=D("14292.63"), locked=D(0))
        current["btc"]["balance"] = D(".0001134270")
        update_wallet(state, current, TICK + 900)
        reconcile(state, order, payload)
        self.assertEqual(state["slots"][0]["qty"], D(".00005994"))
        self.assertEqual(state["slots"][0]["cost"], D("4442.28"))
        self.assertEqual(order["status"], "filled")
        self.assertEqual(order["exchange_status"], "wait")
        self.assertEqual(order["effective_buy_price"], D("4442.28") / D(".00005994"))
        self.assertEqual(buy_reservation(order), D(0))

    def test_existing_production_purchase_recovers_on_scheduled_run_after_restart(self):
        state = self.state()
        live_reset(state, D(15000), "incident-allocation")
        state.update(buy=True, sell=True, error="Quidax returned conflicting fills")
        baseline = {"btc": {"balance": D("0.0000534870"), "locked": D(0)},
                    "ngn": {"balance": D("18734.9123955357"), "locked": D(0)}}
        update_wallet(state, baseline, TICK)
        key = plan_order(state, self.candles, {**self.quote, "ask": D(74038037)}, TICK)
        order = state["orders"][key]
        exchange_id = "6343f43c733f4b908c23ddafc8dc7e3c1796844580626"
        order.update(status="submitted", exchange_id=exchange_id)
        del order["wallet_exclusive"], order["total_budget"]
        self.service.rows[self.user]["tick"] = TICK
        self.client.order.return_value = dict(
            id=exchange_id, market="btcngn", side="buy", status="wait",
            executed_volume=leg("BTC", ".00006"), avg_price=leg("NGN", 74038037),
            trades=[{**buy_fill(exchange_id)["trades"][0], "market": "other"}],
        )
        wallet = {"btc": {"balance": D("0.0001134270"), "locked": D(0)},
                  "ngn": {"balance": D("14292.6301755357"), "locked": D(0)}}
        self.client.snapshot.return_value = ("quidax-account", wallet)
        recovery = TICK + 14400
        self.client.candles.return_value, quote = synthetic_market(recovery, recovery)
        self.client.quote.return_value = quote

        restarted = MemoryLiveService(self.client)
        restarted.rows = deepcopy(self.service.rows)
        with patch("app.trading.live_service.time.time", return_value=recovery):
            self.assertEqual(restarted.run_account(self.user, recovery), 1)
            self.assertEqual(restarted.run_account(self.user, recovery), 0)
        saved = restarted.rows[self.user]["state"]
        holding = saved["slots"][0]
        self.assertEqual(holding["qty"], D("0.00005994"))
        self.assertEqual(saved["wallet"]["btc"]["balance"] - holding["qty"], baseline["btc"]["balance"])
        self.assertEqual(holding["cost"], D("4442.28222"))
        self.assertEqual(holding["holding"], key)
        self.assertEqual(saved["orders"][key]["status"], "filled")
        self.assertEqual(saved["orders"][key]["remaining"], D(0))
        self.assertIsNone(saved["error"])
        sell_qty, sell_price = target(holding)
        self.assertEqual((sell_qty, sell_price), (D("0.00005"), D(75669987)))
        sale = sale_terms(holding)
        self.assertGreaterEqual(sell_qty * sell_price, sale.basis * D("1.02"))
        self.assertLess(sell_qty * (sell_price - 1), sale.basis * D("1.02"))
        self.assertLessEqual(sell_qty * D("1.001"), holding["qty"])
        self.client.submit.assert_not_called()

        again = MemoryLiveService(self.client)
        again.rows = deepcopy(restarted.rows)
        self.client.candles.return_value = []
        self.client.quote.return_value = {**quote, "at": recovery + 900}
        with patch("app.trading.live_service.time.time", return_value=recovery + 900):
            self.assertEqual(again.run_account(self.user, recovery + 900), 1)
        self.assertEqual(again.rows[self.user]["state"]["slots"][0], holding)
        self.assertEqual(len(again.rows[self.user]["state"]["orders"]), 1)
        self.client.submit.assert_not_called()
        self.client.order.assert_called_once_with(exchange_id)

    def test_inherited_market_and_identical_trade_rows_do_not_double_book(self):
        state = self.state()
        state["buy"] = True
        order = state["orders"][plan_order(state, self.candles, self.quote, TICK)]
        order["exchange_id"] = "buy-123"
        data = buy_fill("buy-123")
        trade = data["trades"][0]
        del trade["market"]
        data["trades"].append(deepcopy(trade))
        reconcile(state, order, data)
        self.assertEqual(len(order["fills"]), 1)
        self.assertEqual(state["slots"][0]["qty"], D(".00005994"))

    def test_documented_empty_cancel_releases_only_the_order_reservation(self):
        # Adapt the official order.cancelled example's amount/unit shape to BTC/NGN.
        state = self.state()
        state["buy"] = True
        order = state["orders"][plan_order(state, self.candles, self.quote, TICK)]
        order.update(exchange_id="cancel-123", status="submitted")
        reconcile(state, order, {
            "id": "cancel-123", "market": {"id": "btcngn"}, "side": "buy",
            "status": "cancel", "executed_volume": leg("BTC", "0.0"), "trades": [],
        })
        self.assertEqual(order["status"], "cancelled")
        self.assertEqual(order["fills"], {})
        self.assertFalse(pending(state))
        self.assertEqual(state["slots"][0]["qty"], 0)

    def test_completion_without_a_fee_keeps_an_accounted_partial_fill_unchanged(self):
        # The published order.done example exposes fill totals but no fee.
        state = self.state()
        state["buy"] = True
        order = state["orders"][plan_order(state, self.candles, self.quote, TICK)]
        order.update(exchange_id="buy-123", status="submitted")
        # Explicit zero in this synthetic partial fixture is distinct from missing.
        partial = buy_fill("buy-123", status="partial_active", qty="0.00003", fee="0")
        reconcile(state, order, partial)
        later = buy_fill("buy-123", qty="0.00003")["trades"][0]
        later["id"] = "second-fill"
        del later["fee"]
        completed = {**partial, "status": "done", "executed_volume": leg("BTC", "0.00006"),
                     "trades": [*partial["trades"], later]}
        reconcile(state, order, completed)
        self.assertEqual(order["status"], "filled")
        self.assertEqual(order["remaining"], D(0))
        self.assertEqual(state["slots"][0]["qty"], D("0.00005994"))

    def test_fixed_btc_fees_track_partial_buy_and_sell_at_net_target(self):
        state = self.state()
        state["buy"] = True
        order = state["orders"][plan_order(state, self.candles, self.quote, TICK)]
        order.update(exchange_id="buy-123", status="submitted")
        partial = buy_fill("buy-123", status="partial_active", qty="0.00003")
        del partial["trades"][0]["fee"]
        reconcile(state, order, partial)
        reconcile(state, order, partial)
        slot = state["slots"][0]
        self.assertEqual(slot["qty"], D("0.00002997"))
        self.assertEqual(slot["buy_fee"], D("0.00000003"))
        self.assertEqual(order["fills"]["buy-fill"]["fee_source"], "modeled")
        reconcile(state, order, {**partial, "status": "partially_filled_before_cancelled"})
        state.update(buy=False, sell=True)
        qty, limit = target(slot)
        quote = dict(bid=limit, bid_qty=D(1), ask=limit + 1, ask_qty=D(1))
        self.assertIsNone(plan_order(state, [], {**quote, "bid": limit - 1}, TICK + 900))
        wallet = deepcopy(WALLET)
        wallet["btc"]["balance"] = qty
        update_wallet(state, wallet, TICK + 900)
        self.assertIsNone(plan_order(state, [], quote, TICK + 900))
        update_wallet(state, WALLET, TICK + 900)
        sell = state["orders"][plan_order(state, [], quote, TICK + 900)]
        sell.update(exchange_id="sell-123", status="submitted")
        basis = sale_terms(slot).basis
        half = qty / 2
        fill = dict(id="sell-fill", market={"id": "btcngn"}, volume=leg("BTC", half),
                    price=leg("NGN", limit), total=leg("NGN", half * limit))
        partial = dict(id="sell-123", market={"id": "btcngn"}, side="sell",
                       status="partial_active", executed_volume=leg("BTC", half), trades=[fill])
        reconcile(state, sell, partial)
        reconcile(state, sell, partial)
        self.assertEqual(slot["qty"], D("0.00001996"))
        self.assertEqual(sell["remaining"], half)
        reconcile(state, sell, {**partial, "status": "done", "executed_volume": leg("BTC", qty),
                                "trades": [fill, {**fill, "id": "sell-fill-2"}]})
        self.assertEqual(sell["fills"]["sell-fill"]["fee"], half * D("0.001"))
        self.assertEqual(sell["fills"]["sell-fill"]["currency"], "btc")
        self.assertAlmostEqual(slot["realized"], qty * limit - basis, places=18)
        self.assertGreaterEqual(qty * limit - basis, basis * D("0.02"))
        self.assertEqual(slot["qty"], 0)

    def test_reference_sale_preserves_residual_basis_and_limits_subsequent_cycles(self):
        state = self.state()
        live_reset(state, D(15000), "exact")
        state.update(buy=False, sell=True)
        slot = state["slots"][0]
        slot.update(qty=D("0.00005994"), cost=D("4442.28222"), holding="original")
        sale = sale_terms(slot)
        self.assertEqual((sale.qty, sale.btc_fee, sale.debit, sale.residual_qty),
                         (D("0.00005"), D("0.00000005"), D("0.00005005"), D("0.00000989")))
        self.assertEqual(target(slot), (sale.qty, D(75669987)))
        self.assertEqual(sale.basis.quantize(D(".0000001")), D("3709.3130649"))
        self.assertEqual(sale.residual_basis.quantize(D(".01")), D("732.97"))
        self.assertGreaterEqual(sale.qty * target(slot)[1], D(1000))
        self.assertLess(sale.qty * (target(slot)[1] - 1), sale.basis * D("1.02"))

        for cycle in range(3):
            tick = TICK + cycle * 14400
            state.update(buy=False, sell=True)
            sale = sale_terms(slot)
            qty, price = target(slot)
            quote = dict(bid=price, bid_qty=D(1), ask=price + 1, ask_qty=D(1))
            key = plan_order(state, [], quote, tick)
            order = state["orders"][key]
            order.update(status="submitted", exchange_id=f"sell-{cycle}")
            payload = dict(id=order["exchange_id"], market="btcngn", side="sell", status="done",
                           executed_volume=leg("BTC", qty), trades=[dict(
                               id=f"fill-{cycle}", volume=leg("BTC", qty),
                               price=leg("NGN", price), total=leg("NGN", qty * price),
                           )])
            previous_realized = slot["realized"]
            reconcile(state, order, payload)
            previous_snapshot = deepcopy(state)
            reconcile(state, order, payload)
            self.assertEqual(state, previous_snapshot)
            self.assertAlmostEqual(slot["realized"] - previous_realized, qty * price - sale.basis, places=18)
            self.assertEqual(order["detached_dust"], {"qty": sale.residual_qty, "cost": sale.residual_basis})
            held, basis = retained(state, slot)
            self.assertGreater(held, D(0))
            state.update(buy=True, sell=False)
            candles, quote = synthetic_market(tick, tick)
            quote["ask"] = D(73000000)
            key = plan_order(state, candles, quote, tick)
            buy = state["orders"][key]
            self.assertEqual(buy["slot"], slot["id"])
            self.assertEqual(buy["total_budget"], D(5000) - basis)
            self.assertLessEqual(buy_reservation(buy) + basis, D(5000))
            buy.update(exchange_id=f"buy-{cycle}", status="submitted")
            reconcile(state, buy, buy_fill(buy["exchange_id"], qty=str(buy["qty"])))
            self.assertLessEqual(slot["cost"] + basis, D(5000))
            self.assertEqual(slot["budget"], D(5000))
            self.assertEqual([s["cost"] for s in state["slots"][1:]], [D(0), D(0)])

    def test_pending_sell_keeps_its_limit_and_cancellation_keeps_sellable_btc(self):
        state = self.state()
        state.update(buy=False, sell=True)
        slot = state["slots"][0]
        slot.update(qty=D(".00005994"), cost=D("4442.28222"), holding="bought", target=D(80000000))
        quote = dict(bid=D(80000000), bid_qty=D(1), ask=D(80000001), ask_qty=D(1))
        key = plan_order(state, [], quote, TICK)
        order = state["orders"][key]
        order.update(exchange_id="sell-existing", status="submitted")
        with self.assertRaisesRegex(ValueError, "finish"):
            self.service.action(self.user, "target", SimpleNamespace(slot=slot["id"], holding="bought", price="76000000"))
        self.assertIsNone(plan_order(state, [], quote, TICK + 900))
        payload = dict(id="sell-existing", market="btcngn", side="sell", status="partially_filled_before_cancelled",
                       executed_volume=leg("BTC", ".00002"), trades=[dict(
                           id="partial-sell", volume=leg("BTC", ".00002"), price=leg("NGN", 80000000),
                           total=leg("NGN", 1600), fee=leg("BTC", ".00000002"))])
        reconcile(state, order, payload)
        self.assertEqual(order["limit"], D(80000000))
        self.assertEqual(slot["target"], D(80000000))
        self.assertEqual(slot["qty"], D(".00003992"))
        self.assertEqual(retained(state, slot), (D(0), D(0)))

    def test_fixed_fee_does_not_depend_on_reported_currency_or_amount(self):
        state = self.state()
        state["buy"] = True
        order = state["orders"][plan_order(state, self.candles, self.quote, TICK)]
        order.update(exchange_id="buy-123", status="submitted")
        payload = buy_fill("buy-123", status="partial_active", qty="0.00003", fee="0")
        payload["trades"][0]["fee"] = leg("USDT", "0.01")
        reconcile(state, order, payload)
        payload["trades"][0]["fee"] = leg("BTC", "0")
        reconcile(state, order, payload)
        del payload["trades"][0]["fee"]
        reconcile(state, order, payload)
        self.assertEqual(order["fills"]["buy-fill"]["fee"], D("0.00000003"))
        self.assertEqual(order["fills"]["buy-fill"]["fee_source"], "modeled")

    def test_reset_preserves_wallet_and_blocks_pending(self):
        state = self.state()
        state["buy"] = True
        key = plan_order(state, self.candles, self.quote, TICK)
        with self.assertRaisesRegex(ValueError, "reconciled"):
            live_reset(state, D(15000), "two")
        state["orders"][key]["status"] = "cancelled"
        live_reset(state, D(15000), "two")
        self.assertEqual(state["wallet"], WALLET)
        self.assertEqual(len(state["archive"]), 3)

    @patch("app.trading.quidax.requests.post")
    def test_quidax_submission_is_a_single_limit_request(self, post):
        post.return_value = Mock(status_code=200, **{"json.return_value": {
            "status": "success", "data": {"id": "qdx-order"},
        }})
        self.assertEqual(Quidax("mock-key").submit(dict(
            side="buy", limit=D(70000000), qty=D("0.00006"))), "qdx-order")
        self.assertEqual(post.call_args.kwargs["json"], dict(
            market="btcngn", side="buy", ord_type="limit", price="70000000", volume="0.00006"))
        post.assert_called_once()

    def test_live_authentication_csrf_and_schedule_wiring(self):
        db = Mock()
        db.read_market.return_value = None
        db.identify.return_value = self.user
        db.limited.return_value = False
        application = create_app(dict(CRON_SECRET="x" * 32, QUIDAX_LIVE_ENABLED="false",
                                      QUIDAX_VAULT_KEY=base64.b64encode(bytes(32)).decode()), db)
        browser = TestClient(application)
        self.assertEqual(browser.get("/api/dashboard?mode=live").json(), {"authenticated": False})
        state = fresh_state()
        update_wallet(state, WALLET, TICK)
        db.read.return_value = (fresh_state(), {"id": self.user})
        payload = {"api_key": "mock-key"}
        self.assertEqual(browser.post("/api/live/credential/connect", json=payload).status_code, 401)
        browser.cookies.set("pilot_session", "session")
        with patch("app.main.LiveService.get", return_value=(True, state)) as lookup:
            response = browser.get(f"/api/dashboard?mode=live&user_id={uuid4()}")
            self.assertEqual(response.json()["available"], "20000")
            self.assertEqual(response.json()["connection"], "connected")
            self.assertNotIn("wallet", response.json())
            lookup.assert_called_once_with(self.user)
        self.assertEqual(browser.post("/api/live/credential/connect", json=payload).status_code, 403)
        with patch("app.main.LiveService.credential") as connect:
            response = browser.post("/api/live/credential/connect", json=payload,
                                    headers={"x-csrf-token": pkce("session")})
            self.assertEqual(response.json(), {"ok": True})
            connect.assert_called_once_with(self.user, "connect", "mock-key")
        with patch("app.main.time.time", return_value=TICK), patch("app.main.run_tick", return_value=1), \
                patch("app.main.observe_market"), \
                patch("app.main.LiveService.run_tick", return_value=2) as live_tick:
            response = browser.post("/internal/scheduled", headers={
                "Authorization": "Bearer " + "x" * 32,
                "ce-vssscheduledat": "1970-01-01T01:15:00Z",
            })
            self.assertEqual(response.json(), dict(tick=TICK, users_processed=1, live_users_processed=2))
            live_tick.assert_called_once_with(TICK)
