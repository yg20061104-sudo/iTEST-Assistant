import base64
import hashlib
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlencode, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from chatgpt_plan import AccountManager, ChatGPTPlanClient, PlanError
from chatgpt_plan.client import read_response_stream
from chatgpt_plan.oauth import ISSUER, LoginAttempt
from chatgpt_plan.storage import CredentialStore


def events(*values):
    for value in values:
        yield ("data: " + json.dumps(value)).encode()
        yield b""


def record(**updates):
    value = {"issuer": ISSUER, "subject": "test-user", "email": "test@example.invalid",
             "client_id": "oaiapp_test", "access_token": "FAKE_ACCESS_SECRET",
             "refresh_token": "FAKE_REFRESH_SECRET", "id_token": "FAKE_ID_SECRET",
             "scopes": ["chatgpt.tokens.use.direct"], "expires_at": time.time() + 3600}
    return dict(value, **updates)


class LoginTests(unittest.TestCase):
    def test_pkce_and_host_registration(self):
        attempt = LoginAttempt("urn:uuid:test")
        params = parse_qs(urlparse(attempt.authorization_url("http://127.0.0.1:1234/auth/callback")).query)
        expected = base64.urlsafe_b64encode(hashlib.sha256(attempt.verifier.encode()).digest()).rstrip(b"=").decode()
        self.assertEqual(params["code_challenge"], [expected])
        self.assertEqual(params["client_id"], ["dynamic_agent_client"])
        self.assertIn("agent_name_hint", params)
        self.assertIn("chatgpt.tokens.use.direct", params["scope"][0])

    def test_callback_requires_issued_client_and_state(self):
        attempt = LoginAttempt("host")
        for query in ("code=test&state=wrong&client_id=oaiapp_new",
                      urlencode({"code": "test", "state": attempt.state}),
                      urlencode({"code": "test", "state": attempt.state, "client_id": "dynamic_agent_client"})):
            with self.assertRaises(PlanError):
                attempt.validate_callback(query)
        self.assertEqual(attempt.validate_callback(urlencode({"code": "test", "state": attempt.state,
                                                             "client_id": "oaiapp_new"})), ("test", "oaiapp_new"))

    def test_returning_client_cannot_be_swapped(self):
        attempt = LoginAttempt("host", {"client_id": "oaiapp_saved", "id_token": "hint"})
        query = parse_qs(urlparse(attempt.authorization_url("http://127.0.0.1:1234/auth/callback")).query)
        self.assertNotIn("agent_name_hint", query)
        self.assertEqual(query["id_token_hint"], ["hint"])
        with self.assertRaises(PlanError):
            attempt.validate_callback(urlencode({"state": attempt.state, "code": "test", "client_id": "other"}))

    def test_loopback_callback_accepts_only_matching_attempt(self):
        import urllib.request
        attempt = LoginAttempt("host")
        responses, threads = [], []
        def browser(url):
            params = parse_qs(urlparse(url).query)
            callback = params["redirect_uri"][0] + "?" + urlencode({
                "state": params["state"][0], "code": "local-test", "client_id": "oaiapp_local"})
            def send():
                with urllib.request.urlopen(callback, timeout=3) as response:
                    responses.append(response.status)
            thread = threading.Thread(target=send)
            thread.start()
            threads.append(thread)
            return True
        code, client, redirect = attempt.receive(timeout=4, browser_open=browser)
        for thread in threads:
            thread.join(4)
        self.assertEqual((code, client), ("local-test", "oaiapp_local"))
        self.assertEqual(responses, [200])
        self.assertEqual(urlparse(redirect).hostname, "127.0.0.1")
        self.assertTrue(redirect.endswith("/auth/callback"))

    def test_denied_and_duplicate_callback(self):
        attempt = LoginAttempt("host")
        with self.assertRaises(PlanError) as caught:
            attempt.validate_callback(urlencode({"state": attempt.state, "error": "access_denied"}))
        self.assertEqual(caught.exception.code, "access_denied")
        with self.assertRaises(PlanError):
            attempt.validate_callback("state=x&state=y&code=test")

    def test_invalid_code_reauthorizes_with_issued_client(self):
        store = Mock()
        store.host_id = "host"
        store.save.side_effect = lambda value: value
        manager = AccountManager(store)
        manager._json = Mock(side_effect=[PlanError("expired", "invalid_grant"), {
            "access_token": "fake", "token_type": "Bearer", "id_token": "fake-id", "scope": "chatgpt.tokens.use.direct"}])
        manager.validate_identity = Mock(return_value={"sub": "test"})
        registrations = []
        def receive(attempt, **kwargs):
            registrations.append(attempt.previous.get("client_id"))
            return "code-" + str(len(registrations)), "oaiapp_issued", "http://127.0.0.1:1234/auth/callback"
        with patch.object(LoginAttempt, "receive", receive):
            manager.login()
        self.assertEqual(registrations, [None, "oaiapp_issued"])
        self.assertEqual(manager._json.call_count, 2)

    def test_signed_identity_checks_nonce_audience_and_subject(self):
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
        public["kid"] = "test-key"
        manager = AccountManager(store=Mock())
        manager.discovery = Mock(return_value={"jwks_uri": ISSUER + "/test-jwks"})
        manager._json = Mock(return_value={"keys": [public]})
        claims = {"iss": ISSUER, "aud": "oaiapp_test", "sub": "test-user", "nonce": "nonce",
                  "iat": int(time.time()), "exp": int(time.time()) + 300}
        encoded = jwt.encode(claims, private, algorithm="RS256", headers={"kid": "test-key"})
        self.assertEqual(manager.validate_identity(encoded, "oaiapp_test", "nonce")["sub"], "test-user")
        for client, nonce, subject in [("wrong", "nonce", None), ("oaiapp_test", "wrong", None),
                                        ("oaiapp_test", "nonce", "other-user")]:
            with self.assertRaises(PlanError):
                manager.validate_identity(encoded, client, nonce, subject)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = CredentialStore(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_protected_round_trip_and_stable_host(self):
        saved = self.store.save(record())
        self.assertEqual(self.store.load(saved["profile_id"])["access_token"], "FAKE_ACCESS_SECRET")
        self.assertEqual(CredentialStore(self.root).host_id, self.store.host_id)
        import os
        if os.name == "nt":
            blob = (self.root / (saved["profile_id"] + ".credentials")).read_bytes()
            self.assertNotIn(b"FAKE_ACCESS_SECRET", blob)
        index = (self.root / "accounts.json").read_text()
        self.assertNotIn("FAKE_ACCESS_SECRET", index)
        self.assertNotIn("FAKE_REFRESH_SECRET", index)

    def test_same_email_different_clients_are_separate(self):
        first = self.store.save(record())
        second = self.store.save(record(client_id="oaiapp_other"))
        self.assertNotEqual(first["profile_id"], second["profile_id"])
        self.assertEqual(len(self.store.profiles()), 2)

    def test_cannot_escape_profile_directory(self):
        with self.assertRaises(PlanError):
            self.store.load("../accounts")

    def test_refresh_rotates_and_uses_issued_client(self):
        saved = self.store.save(record(expires_at=0))
        manager = AccountManager(self.store)
        manager._json = Mock(return_value={"access_token": "new", "refresh_token": "rotated", "expires_in": 3600})
        self.assertEqual(manager.access_token(saved["profile_id"]), "new")
        data = manager._json.call_args.kwargs["data"]
        self.assertEqual(data["client_id"], "oaiapp_test")
        self.assertNotIn("scope", data)
        self.assertEqual(self.store.load(saved["profile_id"])["refresh_token"], "rotated")
        self.assertEqual(manager.access_token(saved["profile_id"]), "new")
        self.assertEqual(manager._json.call_count, 1)

    def test_refreshes_serialize_between_store_instances(self):
        saved = self.store.save(record(expires_at=0))
        calls, failures = [], []
        def refresh(*args, **kwargs):
            calls.append(1)
            time.sleep(0.1)
            return {"access_token": "new", "refresh_token": "rotated", "expires_in": 3600}
        def run():
            try:
                manager = AccountManager(CredentialStore(self.root))
                manager._json = refresh
                manager.access_token(saved["profile_id"])
            except Exception as exc:
                failures.append(exc)
        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        self.assertFalse(failures)
        self.assertEqual(len(calls), 1)

    def test_scope_is_required_before_inference(self):
        saved = self.store.save(record(scopes=["openid"]))
        with self.assertRaises(PlanError) as caught:
            AccountManager(self.store).access_token(saved["profile_id"])
        self.assertEqual(caught.exception.code, "plan_not_enabled")

    def test_logout_keeps_registration_without_credentials(self):
        saved = self.store.save(record())
        session = Mock()
        session.post.return_value.status_code = 200
        manager = AccountManager(self.store, session)
        manager.discovery = Mock(return_value={"revocation_endpoint": ISSUER + "/revoke"})
        self.assertTrue(manager.logout(saved["profile_id"]))
        remaining = self.store.load(saved["profile_id"])
        self.assertEqual(remaining["client_id"], "oaiapp_test")
        self.assertNotIn("refresh_token", remaining)
        self.assertFalse(self.store.profiles()[0]["plan_enabled"])


class StreamingTests(unittest.TestCase):
    def test_completed_response(self):
        stream = events({"type": "response.output_text.delta", "delta": "answer"},
                        {"type": "response.completed", "response": {"status": "completed"}})
        self.assertEqual(read_response_stream(stream), "answer")

    def test_partial_stream_never_returns_an_answer(self):
        with self.assertRaises(PlanError) as caught:
            read_response_stream(events({"type": "response.output_text.delta", "delta": "partial"}))
        self.assertEqual(caught.exception.code, "interrupted_stream")

    def test_quota_failure_after_partial_output(self):
        with self.assertRaises(PlanError) as caught:
            read_response_stream(events({"type": "response.output_text.delta", "delta": "partial"},
                {"type": "response.failed", "response": {"error": {"code": "subscription_sharing_usage_limit_exceeded"}}}))
        self.assertEqual(caught.exception.code, "subscription_sharing_usage_limit_exceeded")

    def test_incomplete_or_empty_output_is_not_success(self):
        for event in ({"type": "response.incomplete"}, {"type": "response.completed", "response": {"status": "completed"}}):
            with self.assertRaises(PlanError):
                read_response_stream(events(event))

    def test_request_contract_and_account_models(self):
        manager = MagicMock()
        manager.access_token.return_value = "FAKE"
        manager._json.return_value = {"models": [{"slug": "model-a", "display_name": "A", "visibility": "list"},
                                                  {"slug": "hidden", "visibility": "hidden"}]}
        client = ChatGPTPlanClient("profile", "model-a", manager)
        self.assertEqual(client.list_models(), [{"slug": "model-a", "display_name": "A"}])
        response = manager.session.post.return_value.__enter__.return_value
        response.ok = True
        response.iter_lines.return_value = events({"type": "response.output_text.delta", "delta": "OK"},
                                                  {"type": "response.completed"})
        self.assertEqual(client.generate("Instructions", "Question"), "OK")
        request = manager.session.post.call_args.kwargs["json"]
        self.assertEqual(set(request), {"model", "instructions", "input", "store", "stream"})
        self.assertFalse(request["store"])
        self.assertTrue(request["stream"])
        self.assertEqual(request["input"][0]["role"], "user")


if __name__ == "__main__":
    unittest.main()
