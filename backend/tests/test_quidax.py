from unittest import TestCase
from unittest.mock import Mock, patch

import requests

from app.trading.quidax import QuidaxConnectionError, verify_wallet_access


class QuidaxWalletTests(TestCase):
    @patch("app.trading.quidax.requests.get")
    def test_verifies_wallet_access_at_fixed_bearer_authenticated_endpoints(self, get):
        get.side_effect = [
            Mock(status_code=200, **{"json.return_value": {
                "status": "success", "data": {"currency": currency},
            }})
            for currency in ("btc", "ngn")
        ]
        verify_wallet_access("mock-key")
        self.assertEqual(
            [call.args[0] for call in get.call_args_list],
            [f"https://openapi.quidax.io/exchange-open-api/api/v1/users/me/wallets/{currency}"
             for currency in ("btc", "ngn")],
        )
        for call in get.call_args_list:
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer mock-key")
            self.assertEqual(call.kwargs["timeout"], (3, 5))
            self.assertFalse(call.kwargs["allow_redirects"])

    @patch("app.trading.quidax.requests.get")
    def test_sanitizes_timeout_and_does_not_retry(self, get):
        get.side_effect = requests.Timeout("mock-key")
        with self.assertRaisesRegex(QuidaxConnectionError, "^Quidax wallet request timed out$"):
            verify_wallet_access("mock-key")
        get.assert_called_once()

    @patch("app.trading.quidax.requests.get")
    def test_does_not_follow_redirects_or_expose_provider_errors(self, get):
        for status in (302, 401, 403, 429, 500):
            with self.subTest(status=status):
                get.reset_mock()
                get.return_value = Mock(status_code=status, text="mock-key")
                with self.assertRaises(QuidaxConnectionError) as error:
                    verify_wallet_access("mock-key")
                self.assertNotIn("mock-key", str(error.exception))
                get.assert_called_once()

    @patch("app.trading.quidax.requests.get")
    def test_rejects_wrong_wallet_malformed_response_and_header_injection(self, get):
        get.return_value = Mock(status_code=200, **{"json.return_value": {
            "status": "success", "data": {"currency": "eth"},
        }})
        with self.assertRaisesRegex(QuidaxConnectionError, "unexpected wallet"):
            verify_wallet_access("mock-key")
        get.return_value.json.side_effect = ValueError("mock-key")
        with self.assertRaisesRegex(QuidaxConnectionError, "^Quidax returned an invalid wallet response$"):
            verify_wallet_access("mock-key")
        get.reset_mock()
        with self.assertRaisesRegex(QuidaxConnectionError, "credential format"):
            verify_wallet_access("mock-key\r\n")
        get.assert_not_called()
