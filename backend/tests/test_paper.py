import base64
import copy
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from uuid import uuid4

from cryptography.exceptions import InvalidTag

from fastapi.testclient import TestClient

from app.main import create_app
from app.trading.engine import (FEE, LOT, account, cancel, detect, evaluate, fill, intent, override,
                    reserve, reset, sell_terms, settle, split)
from app.trading.scheduler import run_tick, synthetic_market
from app.security import CredentialVault, pkce
from app.store import Store, digest

RECOVERY = 4500
EXIT = 5400


def configured():
    state = account()
    reset(state, D(15000), "initial")
    state.update(consent=True, buy=True, sell=True)
    return state


def tick(state, at=RECOVERY):
    candles, quote = synthetic_market(at, at)
    evaluate(state, candles, quote, at, at)
    settle(state, quote)


class StrategyTests(unittest.TestCase):
    def test_exact_budget(self):
        self.assertEqual(split(D("15000.01")), [D("5000.01"), D(5000), D(5000)])
        for invalid in ("14999.99", "15000.001", "NaN", "Infinity"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                split(D(invalid))

    def test_one_buy_per_event(self):
        state = configured()
        tick(state)
        tick(state)
        self.assertEqual(len(state["orders"]), 1)
        self.assertEqual(sum(bool(slot["qty"]) for slot in state["slots"]), 1)
        self.assertEqual(len(state["events"]), 1)
        tick(state, RECOVERY + 14400)
        self.assertEqual(len(state["events"]), 2)

    def test_replay_with_sustained_rebound(self):
        candles, _ = synthetic_market(RECOVERY + 900, RECOVERY + 900)
        self.assertIsNotNone(detect(candles, RECOVERY))
        self.assertIsNone(detect(candles, RECOVERY + 900))

    def test_gap_and_incomplete_boundary(self):
        candles, _ = synthetic_market(RECOVERY, RECOVERY)
        self.assertIsNone(detect(candles[:-1], RECOVERY))
        self.assertIsNone(detect(candles[:-10] + candles[-8:], RECOVERY))

    def test_no_intrabar_rebound(self):
        candles = [(i * 60, D(100), D(100), D(100)) for i in range(60)]
        candles.append((3600, D(100), D(97), D(100)))
        self.assertIsNone(detect(candles, 3600))

    def test_controls_and_consent(self):
        for disabled in ("buy", "consent"):
            state = configured()
            state[disabled] = False
            tick(state)
            self.assertFalse(state["orders"])
        state = configured()
        tick(state)
        state["sell"] = False
        tick(state, EXIT)
        self.assertEqual(len(state["orders"]), 1)

    def test_net_price_and_rounding(self):
        state = configured()
        tick(state)
        slot = state["slots"][0]
        qty, target = sell_terms(slot)
        self.assertGreaterEqual(qty * target * (1 - FEE), slot["cost"] * D("1.02"))
        self.assertLess(qty * (target - 1) * (1 - FEE), slot["cost"] * D("1.02"))
        tick(state, EXIT)
        self.assertGreaterEqual(slot["realized"], D(0))

    def test_loss_override_and_next_holding(self):
        state = configured()
        tick(state)
        slot = state["slots"][0]
        override(state, slot, D(70000000))
        tick(state)
        self.assertIsNone(slot["target"])
        # The sold holding and its dust close without replaying the original buy.
        self.assertFalse(slot["qty"])
        self.assertLess(slot["realized"], D(0))
        tick(state, RECOVERY + 14400)
        self.assertIsNone(slot["target"])
        self.assertTrue(slot["qty"])

    def test_cap_reservations(self):
        state = configured()
        state["cash"] = D(6000)
        first, second, _ = state["slots"]
        intent(state, first, "buy", D(75000000), D("0.00006"), "a")
        self.assertEqual(reserve(state), D(4500))
        with self.assertRaises(ValueError):
            intent(state, second, "buy", D(75000000), D("0.00006"), "b")
        self.assertEqual(len(state["orders"]), 1)

    def test_partial_unknown_duplicate_and_reset(self):
        state = configured()
        slot = state["slots"][0]
        order = intent(state, slot, "buy", D(75000000), D("0.00006"), "a")
        fill(state, order, "f1", D("0.00003"), D(74000000))
        self.assertEqual(order["status"], "partial")
        self.assertEqual(slot["qty"], D("0.00003") * (1 - FEE))
        self.assertEqual(slot["cost"], D(2220))
        order["status"] = "unknown"
        fill(state, order, "f1", D("0.00003"), D(74000000))
        resumed = copy.deepcopy(state)
        reset(resumed, D(18000), "same")
        reset(resumed, D(20000), "same")
        self.assertEqual(resumed["orders"][order["id"]]["status"], "cancelled")
        self.assertEqual(resumed["btc"], state["btc"])
        self.assertEqual(resumed["archive"][0]["qty"], slot["qty"])
        self.assertEqual(sum(s["budget"] for s in resumed["slots"]), D(18000))

    def test_cancel_replace_and_oversell(self):
        state = configured()
        tick(state)
        slot = state["slots"][0]
        qty, target = sell_terms(slot)
        order = intent(state, slot, "sell", target, qty)
        with self.assertRaises(ValueError):
            intent(state, slot, "sell", target, qty)
        override(state, slot, target + 1)
        self.assertEqual(order["status"], "cancelled")
        with self.assertRaises(ValueError):
            intent(state, slot, "sell", target + 1, qty + LOT)

    def test_reject_and_expire_release_cash(self):
        for terminal in ("rejected", "expired"):
            state = configured()
            order = intent(state, state["slots"][0], "buy", D(75000000), D("0.00006"), "a")
            cancel(state, order, terminal)
            self.assertEqual(reserve(state), 0)
            self.assertEqual(state["btc"], 0)
            self.assertIn("a", state["events"])

    def test_stale_quote_and_missed_run(self):
        state = configured()
        candles, quote = synthetic_market(RECOVERY, RECOVERY)
        evaluate(state, candles, quote, RECOVERY, RECOVERY + 61)
        self.assertFalse(state["orders"])
        tick(state, RECOVERY + 900)
        self.assertFalse(state["orders"])

    def test_credential_ciphertext_tenant_bound(self):
        vault = CredentialVault(base64.b64encode(bytes(32)).decode())
        user = uuid4()
        ciphertext = vault.seal(user, "synthetic-secret")
        self.assertNotIn(b"synthetic-secret", ciphertext)
        self.assertNotEqual(ciphertext, vault.seal(user, "synthetic-secret"))
        self.assertEqual(vault.open(user, ciphertext), "synthetic-secret")
        with self.assertRaises(InvalidTag):
            vault.open(uuid4(), ciphertext)


def app_config():
    return dict(GOOGLE_CLIENT_ID="test-client", GOOGLE_CLIENT_SECRET="test-secret",
                GOOGLE_REDIRECT_URI="http://localhost/api/auth/callback", CRON_SECRET="p" * 40)


def schedule_headers(at=RECOVERY):
    return {
        "Authorization": "Bearer " + "p" * 40,
        "ce-vssscheduledat": datetime.fromtimestamp(at, timezone.utc).isoformat(),
    }


def post_action(client, operation, fields, session):
    return client.post("/api/action/" + operation, json=fields, headers={"X-CSRF-Token": pkce(session)})


class WebTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.read_market.return_value = None
        self.db.limited.return_value = False
        self.client = TestClient(create_app(app_config(), self.db), follow_redirects=False)

    def test_oauth_state_nonce_and_pkce(self):
        response = self.client.get("/api/auth/google")
        self.assertEqual(response.status_code, 302)
        self.assertIn("scope=openid+email+profile", response.headers["location"])
        _, state, nonce, verifier = self.db.challenge.call_args.args
        self.db.consume.return_value = (state, nonce, verifier)
        self.assertEqual(self.client.get("/api/auth/callback?state=wrong&code=code").status_code, 400)
        claims = dict(sub="user", email="a@example.com", email_verified=True, nonce=nonce,
                      name="Ada Pilot", picture="https://lh3.googleusercontent.com/example")
        with patch("app.main.requests.post") as post, patch("app.main.verify_oauth2_token", return_value=claims) as verify:
            post.return_value.json.return_value = {"id_token": "mock-signed-token"}
            response = self.client.get(f"/api/auth/callback?state={state}&code=code")
            self.assertEqual(response.status_code, 303)
            self.assertIn("HttpOnly", response.headers.get_list("set-cookie")[0])
            self.assertEqual(post.call_args.kwargs["data"]["code_verifier"], verifier)
            self.assertEqual(verify.call_args.args[-1], "test-client")
            self.db.login.assert_called_once()
            self.assertEqual(self.db.login.call_args.kwargs, {
                "display_name": "Ada Pilot", "photo_url": "https://lh3.googleusercontent.com/example",
            })
            self.client.cookies.set("pilot_oauth", "challenge")
            claims["nonce"] = "invalid"
            self.assertEqual(self.client.get(f"/api/auth/callback?state={state}&code=code").status_code, 400)

    def test_scheduler_rejects_authorization_and_overruns(self):
        self.assertEqual(self.client.post("/internal/scheduled").status_code, 404)
        self.db.limited.return_value = True
        self.assertEqual(self.client.post("/internal/scheduled", headers=schedule_headers()).status_code, 429)

    def test_mutation_needs_session_and_csrf(self):
        self.assertEqual(self.client.post("/api/action/consent", json={"agree": True}).status_code, 401)
        self.client.cookies.set("pilot_session", "example")
        self.db.identify.return_value = uuid4()
        self.assertEqual(self.client.post("/api/action/consent", json={"agree": True}).status_code, 403)
        self.db.edit.assert_not_called()

    def test_decimal_dashboard_and_holding_preview(self):
        state = configured()
        tick(state)
        user = uuid4()
        self.client.cookies.set("pilot_session", "example")
        self.db.identify.return_value = user
        profile = dict(id=user, display_name="Ada Pilot", email="ada@example.com",
                       photo_url="https://lh3.googleusercontent.com/example")
        self.db.read.return_value = (state, profile)
        self.db.edit.side_effect = lambda _: nullcontext((None, state))
        response = self.client.get(f"/api/dashboard?user_id={uuid4()}")
        self.db.read.assert_called_once_with(user)
        self.assertEqual(response.headers["cache-control"], "no-store")
        account_view = response.json()
        self.assertEqual(account_view["profile"], {**profile, "id": str(user)})
        self.assertEqual(len(account_view["slots"]), 3)
        self.assertIsInstance(account_view["slots"][0]["qty"], str)
        slot = state["slots"][0]
        form = dict(slot=slot["id"], holding=slot["holding"], price="70000000")
        preview = post_action(self.client, "preview", form, "example").json()
        self.assertLess(D(preview["profit"]), 0)
        self.assertEqual(post_action(self.client, "target", dict(form, holding="stale"), "example").status_code, 400)
        self.assertEqual(post_action(self.client, "target", form, "example").status_code, 200)
        self.assertEqual(slot["target"], D("70000000"))

    def test_dashboard_omits_profile_for_missing_and_expired_sessions(self):
        self.assertEqual(self.client.get("/api/dashboard").json(), {"authenticated": False})
        self.client.cookies.set("pilot_session", "expired")
        self.db.identify.return_value = None
        self.assertEqual(self.client.get("/api/dashboard").json(), {"authenticated": False})
        self.db.read.assert_not_called()

    def test_legacy_stored_user_gets_email_fallback(self):
        store = Store("postgresql://example@ep-test.us-east-2.aws.neon.tech/paper?sslmode=require")
        conn = Mock()
        conn.execute.return_value.fetchone.return_value = ("{}", "alice@example.com")
        user = uuid4()
        with patch.object(store, "connect", return_value=nullcontext(conn)):
            state, profile = store.read(user)
        self.assertEqual(state, {})
        self.assertEqual(profile, dict(id=user, display_name="alice", email="alice@example.com",
                                       photo_url=None))
        self.assertEqual(conn.execute.call_args.args[1], (user,))

    def test_delayed_delivery_uses_original_tick_and_skips_stale(self):
        with patch("app.main.observe_market") as observe, \
                patch("app.main.time.time", return_value=RECOVERY + 850), \
                patch("app.main.run_tick", return_value=1) as run:
            response = self.client.post("/internal/scheduled", headers=schedule_headers())
            self.assertEqual(response.json(), {"tick": RECOVERY, "users_processed": 1})
            self.assertEqual(run.call_args.args[-2:], (RECOVERY, RECOVERY + 850))
            self.assertEqual(observe.call_args.args[:2], (self.db, RECOVERY))
            observe.assert_called_once()
        with patch("app.main.time.time", return_value=RECOVERY + 900), patch("app.main.run_tick") as run:
            response = self.client.post("/internal/scheduled", headers=schedule_headers())
            self.assertEqual(response.json()["skipped"], "stale")
            run.assert_not_called()

    def test_market_observation_runs_when_scheduled_trading_cannot_proceed(self):
        with patch("app.main.time.time", return_value=RECOVERY), \
                patch("app.main.run_tick", side_effect=ValueError("Paper boundary unavailable")), \
                patch("app.main.observe_market") as observe:
            response = self.client.post("/internal/scheduled", headers=schedule_headers())
        self.assertEqual(response.status_code, 503)
        observe.assert_called_once()
        self.assertEqual(observe.call_args.args[:2], (self.db, RECOVERY))

    def test_production_store_requires_neon_direct_tls(self):
        Store("postgresql://example@ep-test.us-east-2.aws.neon.tech/paper?sslmode=require")
        for dsn in (
            "postgresql://user@localhost/paper?sslmode=require",
            "postgresql://user@ep-test.neon.tech/paper",
            "postgresql://user@ep-test-pooler.neon.tech/paper?sslmode=require",
        ):
            with self.subTest(dsn=dsn), self.assertRaises(ValueError):
                Store(dsn)


@unittest.skipUnless(os.environ.get("BTCPILOT_TEST_DATABASE"), "disposable Neon test DSN unavailable")
class PostgreSQLTests(unittest.TestCase):
    def setUp(self):
        self.db = Store(os.environ["BTCPILOT_TEST_DATABASE"])
        self.db.migrate()
        with self.db.connect() as conn:
            conn.execute("TRUNCATE pilot_users,pilot_ticks,pilot_rate,pilot_oauth CASCADE")
        self.db.login("google-a", "a@example.com", "session-a")
        self.db.login("google-b", "b@example.com", "session-b")
        self.a = self.db.identify("session-a")
        self.b = self.db.identify("session-b")

    def test_concurrent_tick_and_restart(self):
        with self.db.edit(self.a) as (_, state):
            state.update(configured())
        candles, quote = synthetic_market(RECOVERY, RECOVERY)
        with ThreadPoolExecutor(max_workers=4) as pool:
            result = list(pool.map(lambda _: run_tick(self.db, candles, quote, RECOVERY, RECOVERY), range(4)))
        self.assertEqual(sum(result), 2)
        restarted = Store(self.db.dsn)
        self.assertEqual(run_tick(restarted, candles, quote, RECOVERY, RECOVERY), 0)
        state, _ = restarted.read(self.a)
        self.assertEqual(len(state["orders"]), 1)
        self.assertEqual(len(state["events"]), 1)
        self.assertFalse(restarted.read(self.b)[0]["orders"])

    def test_web_tenant_isolation_and_vault(self):
        with self.db.edit(self.b) as (_, state):
            state.update(configured())
            tick(state)
            other_slot = state["slots"][0]["id"]
        vault = CredentialVault(base64.b64encode(bytes(32)).decode())
        self.db.save_credential(self.b, vault, "test-secret-value")
        client = TestClient(create_app(app_config(), self.db))
        client.cookies.set("pilot_session", "session-a")
        page = client.get("/api/dashboard")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(other_slot, page.text)
        self.assertNotIn("test-secret-value", page.text)
        self.assertEqual(post_action(client, "target", {"slot": other_slot, "price": "1"}, "session-a").status_code, 404)
        self.assertIsNone(self.db.read(self.b)[0]["slots"][0]["target"])
        with self.db.connect() as conn:
            sealed, = conn.execute("SELECT ciphertext FROM pilot_credentials WHERE user_id=%s",
                                   (self.b,)).fetchone()
            self.assertEqual(vault.open(self.b, sealed), "test-secret-value")
            session_hash, = conn.execute("SELECT token_hash FROM pilot_sessions WHERE user_id=%s",
                                         (self.b,)).fetchone()
            self.assertEqual(session_hash, digest("session-b"))

    def test_http_tick_runs_autonomously_and_target_preview(self):
        client = TestClient(create_app(app_config(), self.db), follow_redirects=False)
        client.cookies.set("pilot_session", "session-a")
        actions = [
            ("consent", {"agree": True}),
            ("reset", {"allocation": "15000.01", "reset_id": uuid4().hex}),
            ("buy", {"enable": True}),
            ("sell", {"enable": True}),
            ("logout", {}),
        ]
        for operation, fields in actions:
            self.assertEqual(post_action(client, operation, fields, "session-a").status_code, 200)
        with patch("app.main.time.time", return_value=RECOVERY), patch("app.main.observe_market"):
            response = client.post("/internal/scheduled", headers=schedule_headers())
            self.assertEqual(response.json()["users_processed"], 2)
            self.assertEqual(client.post("/internal/scheduled", headers=schedule_headers()).json()["users_processed"], 0)
        state, _ = self.db.read(self.a)
        slot = state["slots"][0]
        self.assertTrue(slot["qty"])
        self.db.login("google-a", "a@example.com", "fresh-a")
        client.cookies.set("pilot_session", "fresh-a")
        self.assertEqual(client.get("/api/dashboard").status_code, 200)
        form = dict(slot=slot["id"], holding=slot["holding"], price="70000000")
        self.assertLess(D(post_action(client, "preview", form, "fresh-a").json()["profit"]), 0)
        self.assertEqual(post_action(client, "target", dict(form, holding="stale"), "fresh-a").status_code, 400)
        self.assertEqual(post_action(client, "target", form, "fresh-a").status_code, 200)
        self.assertEqual(self.db.read(self.a)[0]["slots"][0]["target"], D(70000000))


if __name__ == "__main__":
    unittest.main()
