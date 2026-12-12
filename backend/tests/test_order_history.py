from copy import deepcopy
from decimal import Decimal as D
from unittest import TestCase

from app.order_history import record_exchange_observation, summarize_orders, timestamp


def order(key="old", **kwargs):
    return dict(id=key, slot="one", side="sell", qty=D(".00006"), status="filled",
                limit=D(74000000), exchange_id="exchange-1", remaining=D(0), fills={}, **kwargs)


def state(*orders):
    return dict(slots=[{"id": "one"}], archive=[{"id": f"archive-{n}"} for n in range(3)],
                orders={o["id"]: o for o in orders}, audit=[])


def fill(**kwargs):
    return dict(qty=D(".00003"), price=D(75000000), fee=D(".00000003"), currency="btc", **kwargs)


class OrderHistoryTests(TestCase):
    def test_live_prefers_latest_linked_fill_and_preserves_history(self):
        o = order(submitted_at=1797119940, reconciled_at=1797120900)
        o["fills"] = {"a": fill(gross=D(2250), fee_source="reported", realized_pnl=D(45)),
                      "b": fill(gross=D(2310), fee_source="modeled", realized_pnl=D(46))}
        record_exchange_observation(o, {"created_at": "2026-12-12T22:00:00Z",
                                       "done_at": "2026-12-12T23:03:00Z", "trades": [
            {"id": "a", "created_at": "2026-12-12T22:55:00Z"},
            {"id": "b", "created_at": "2026-12-13T00:02:00+01:00"},
            {"id": "unlinked", "created_at": "2026-12-15T00:00:00Z"},
        ]})
        data = state(o)
        original = deepcopy(data)
        row, = summarize_orders(data, live=True)
        self.assertEqual(row["history_time"], {"at": "2026-12-12T23:02:00+00:00", "source": "exchange_fill"})
        self.assertEqual((row["position"], row["trade_value"], row["average_price"], row["realized_pnl"]),
                         (1, D(4560), D(76000000), D(91)))
        self.assertTrue(row["realized_modeled"])
        self.assertEqual({fee["source"] for fee in row["fees"]}, {"modeled", "confirmed"})
        self.assertEqual(data, original)

    def test_historical_wallet_fill_uses_submission_label_without_fabricating_execution_or_profit(self):
        o = order(submitted_at=1797119940)
        o.update(slot="archive-1", fills={"wallet:buy": fill(fee_source="modeled")})
        record_exchange_observation(o, {"updated_at": "2026-12-12T23:03:00Z",
                                      "trades": [{"id": "wallet:buy", "created_at": "2026-12-12T23:01:00Z"}]})
        row, = summarize_orders(state(o), live=True)
        self.assertEqual(row["position"], 2)
        self.assertEqual(row["history_time"]["source"], "submission_attempt")
        self.assertEqual(row["average_source"], "wallet")
        self.assertIsNone(row["realized_pnl"])

    def test_pending_failed_cancelled_and_partial_rows_sort_by_creation(self):
        old, failed, fresh, partial = (order("old"), order("failed", tick=1797100800),
                                      order("fresh", submitted_at=1797120900), order("partial", tick=1797101700))
        old.update(status="cancelled")
        failed.update(status="failed")
        fresh.update(status="submitted")
        partial.update(status="partial", fills={"fill": fill(realized_pnl=D(45))})
        rows = summarize_orders(state(old, fresh, failed, partial), live=True)
        self.assertEqual([r["status"] for r in rows], ["submitted", "partial", "failed", "cancelled"])
        self.assertIsNone(rows[0]["trade_value"])
        self.assertEqual(rows[1]["trade_value"], D(2250))
        self.assertIsNone(rows[1]["realized_pnl"])
        self.assertIsNone(rows[-1]["history_time"])

    def test_paper_quote_is_simulated_and_naive_exchange_times_are_invalid(self):
        o = order()
        o["fills"] = {"1797119940": fill(realized_pnl=D(18))}
        row, = summarize_orders(state(o), live=False)
        self.assertEqual(row["history_time"]["source"], "simulated_quote")
        self.assertEqual(row["fees"][0]["source"], "simulated")
        self.assertEqual(row["realized_pnl"], D(18))
        self.assertIsNone(timestamp("2026-12-12T23:00:00"))
