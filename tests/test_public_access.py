import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from persistence import SESSION_SECONDS
from server import SweetBotHandler, public_origin


class PublicAccessTests(unittest.TestCase):
    def handler(self, host="sweetbot.example.com", **headers):
        handler = object.__new__(SweetBotHandler)
        handler.headers = {"Host": host, **headers}
        handler.server = SimpleNamespace(
            server_port=8765,
            public_origin="https://sweetbot.example.com",
            store=Mock(),
        )
        handler.send_json = Mock()
        handler.send_body = Mock()
        handler.send_error = Mock()
        return handler

    def test_public_url_normalizes_https_and_rejects_paths_and_credentials(self):
        self.assertEqual(public_origin("https://SweetBot.example.com:443/"), "https://sweetbot.example.com")
        self.assertEqual(public_origin("https://sweetbot.example.com:8443"), "https://sweetbot.example.com:8443")
        for invalid in ("http://example.com", "https://example.com/register", "https://a@example.com",
                        "https://example.com?test", "https://example.com:0"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                public_origin(invalid)

    def test_public_homepage_requires_no_proxy_headers_or_account(self):
        handler = self.handler()
        handler.path = "/"
        handler.dispatch("GET")
        handler.send_body.assert_called_once()
        self.assertEqual(handler.send_body.call_args.args[0], 200)
        self.assertIn(b'id="register-form"', handler.send_body.call_args.args[2])
        handler.server.store.user.assert_not_called()

    def test_public_registration_sets_secure_cookie(self):
        handler = self.handler(Origin="https://sweetbot.example.com")
        handler.path = "/api/register"
        handler.read_json = Mock(return_value={
            "account": "user1", "password": "test registration phrase", "timezone": "UTC",
        })
        handler.server.store.account.return_value = "test-token"
        handler.dispatch("POST")
        handler.server.store.account.assert_called_once_with(
            "user1", "test registration phrase", "UTC", language="en", start_session=True,
        )
        handler.send_json.assert_called_once_with(
            201, {}, f"sweetbot_session=test-token; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_SECONDS}; Secure",
        )

    def test_private_reports_and_cross_origin_registration_are_protected(self):
        handler = self.handler(Origin="https://another.example.com")
        handler.path = "/api/register"
        handler.dispatch("POST")
        self.assertEqual(handler.send_json.call_args.args[0], 403)
        handler.server.store.account.assert_not_called()

        handler.path = "/api/reports"
        handler.server.store.user.return_value = None
        handler.dispatch("GET")
        self.assertEqual(handler.send_json.call_args.args[0], 401)
        handler.server.store.reports.assert_not_called()

    def test_forwarded_host_cannot_substitute_for_the_configured_hostname(self):
        handler = self.handler("another.example.com", **{"X-Forwarded-Host": "sweetbot.example.com"})
        self.assertIsNone(handler.request_origin())
        handler.path = "/"
        handler.dispatch("GET")
        handler.send_error.assert_called_once_with(404)

    def test_localhost_remains_available_without_https(self):
        handler = self.handler("localhost:8765")
        self.assertEqual(handler.request_origin(), "http://localhost:8765")
        self.assertNotIn("Secure", handler.session_cookie("test-token", SESSION_SECONDS))

    def test_public_origin_with_custom_port_matches_only_that_port(self):
        handler = self.handler("sweetbot.example.com:8443")
        handler.server.public_origin = "https://sweetbot.example.com:8443"
        self.assertEqual(handler.request_origin(), handler.server.public_origin)
        handler.headers["Host"] = "sweetbot.example.com:8443:443"
        self.assertIsNone(handler.request_origin())
