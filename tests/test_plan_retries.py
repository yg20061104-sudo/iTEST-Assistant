"""Deterministic recovery tests; no real accounts or requests are used."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

import requests

from chatgpt_plan.client import ChatGPTPlanClient
from chatgpt_plan.errors import PlanError, retry_after_seconds


def response(status=200, *, code="", headers=None, events=None):
    result = MagicMock()
    result.__enter__.return_value = result
    result.status_code = status
    result.ok = status < 400
    result.headers = headers or {}
    result.json.return_value = {"error": {"code": code}} if code else {}
    values = events if events is not None else [
        {"type": "response.output_text.delta", "delta": "COMPLETE"},
        {"type": "response.completed"},
    ]
    lines = []
    for event in values:
        lines.extend([("data: " + json.dumps(event)).encode(), b""])
    result.iter_lines.return_value = iter(lines)
    return result


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.manager = Mock()
        self.manager.access_token.return_value = "FAKE_ACCESS"
        self.client = ChatGPTPlanClient("fake-profile", "fake-model", self.manager)
        sleeper = patch("chatgpt_plan.client.time.sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)
        jitter = patch("chatgpt_plan.client.random.uniform", return_value=0)
        jitter.start()
        self.addCleanup(jitter.stop)

    def test_http_overload_retries_only_the_failed_request(self):
        self.manager.session.post.side_effect = [response(), response(503, code="server_is_overloaded"), response()]
        self.assertEqual(self.client.generate("RULES", "GROUP-A"), "COMPLETE")
        self.assertEqual(self.client.generate("RULES", "GROUP-B"), "COMPLETE")
        questions = [call.kwargs["json"]["input"][0]["content"] for call in self.manager.session.post.call_args_list]
        self.assertEqual(questions, ["GROUP-A", "GROUP-B", "GROUP-B"])
        self.sleep.assert_called_once_with(2)

    def test_pre_output_stream_overload_can_recover(self):
        self.manager.session.post.side_effect = [response(events=[
            {"type": "response.created"},
            {"type": "response.failed", "response": {"error": {"code": "server_is_overloaded"}}},
        ]), response()]
        self.assertEqual(self.client.generate("RULES", "QUESTION"), "COMPLETE")
        self.assertEqual(self.manager.session.post.call_count, 2)

    def test_pre_output_stream_error_keeps_server_delay(self):
        self.manager.session.post.side_effect = [response(headers={"Retry-After": "15"}, events=[
            {"type": "response.failed", "response": {"error": {"code": "server_is_overloaded"}}},
        ]), response()]
        self.assertEqual(self.client.generate("RULES", "QUESTION"), "COMPLETE")
        self.sleep.assert_called_once_with(15)

    def test_stream_failure_after_output_is_not_replayed(self):
        for output in ({"type": "response.output_text.delta", "delta": "PARTIAL"},
                       {"type": "response.output_item.added", "item": {"type": "message"}},
                       {"type": "response.reasoning_summary_text.delta", "delta": "REASONING"}):
            with self.subTest(output=output["type"]):
                self.manager.session.post.reset_mock()
                self.manager.session.post.side_effect = [response(events=[output,
                    {"type": "response.failed", "response": {"error": {"code": "server_is_overloaded"}}}])]
                with self.assertRaises(PlanError) as caught:
                    self.client.generate("RULES", "QUESTION")
                self.assertFalse(caught.exception.retryable)
                self.assertEqual(self.manager.session.post.call_count, 1)
        self.sleep.assert_not_called()

    def test_retries_are_bounded(self):
        self.manager.session.post.side_effect = [response(503, code="server_is_overloaded") for _ in range(3)]
        with self.assertRaises(PlanError) as caught:
            self.client.generate("RULES", "QUESTION")
        self.assertEqual(caught.exception.code, "server_is_overloaded")
        self.assertEqual(self.manager.session.post.call_count, 3)
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [2, 4])

    def test_retry_after_is_a_minimum(self):
        self.manager.session.post.side_effect = [response(503, headers={"Retry-After": "20"}), response()]
        self.assertEqual(self.client.generate("RULES", "QUESTION"), "COMPLETE")
        self.sleep.assert_called_once_with(20)

    def test_long_server_delay_is_not_shortened(self):
        self.manager.session.post.side_effect = [response(503, headers={"Retry-After": "120"})]
        with self.assertRaises(PlanError):
            self.client.generate("RULES", "QUESTION")
        self.assertEqual(self.manager.session.post.call_count, 1)
        self.sleep.assert_not_called()

    def test_total_wait_budget_is_bounded(self):
        self.manager.session.post.side_effect = [response(503, headers={"Retry-After": "40"}) for _ in range(2)]
        with self.assertRaises(PlanError):
            self.client.generate("RULES", "QUESTION")
        self.assertEqual(self.manager.session.post.call_count, 2)
        self.sleep.assert_called_once_with(40)

    def test_action_required_errors_are_not_retried(self):
        for status, code in ((429, "subscription_sharing_usage_limit_exceeded"),
                             (429, "insufficient_quota"), (429, "organization_usage_limit_exceeded"),
                             (429, "project_spend_limit_exceeded"), (401, "invalid_token"),
                             (403, "access_denied"), (400, "invalid_request_error")):
            with self.subTest(status=status, code=code):
                self.manager.session.post.reset_mock()
                self.manager.session.post.side_effect = [response(status, code=code)]
                with self.assertRaises(PlanError):
                    self.client.generate("RULES", "QUESTION")
                self.assertEqual(self.manager.session.post.call_count, 1)
        self.sleep.assert_not_called()

    def test_temporary_rate_limit_can_recover(self):
        self.manager.session.post.side_effect = [response(429, code="slow_down"), response()]
        self.assertEqual(self.client.generate("RULES", "QUESTION"), "COMPLETE")
        self.assertEqual(self.manager.session.post.call_count, 2)

    def test_cancel_before_request_avoids_network(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(PlanError) as caught:
            self.client.generate("RULES", "QUESTION", cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        self.manager.session.post.assert_not_called()

    def test_cancel_during_backoff_avoids_next_attempt(self):
        cancel = threading.Event()
        self.manager.session.post.side_effect = [response(503)]
        with patch.object(cancel, "wait", return_value=True) as wait:
            with self.assertRaises(PlanError) as caught:
                self.client.generate("RULES", "QUESTION", cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        self.assertEqual(self.manager.session.post.call_count, 1)
        wait.assert_called_once_with(2)

    def test_network_failure_before_stream_can_recover(self):
        self.manager.session.post.side_effect = [requests.ConnectionError("FAKE"), response()]
        self.assertEqual(self.client.generate("RULES", "QUESTION"), "COMPLETE")
        self.assertEqual(self.manager.session.post.call_count, 2)

    def test_network_failure_during_stream_is_not_replayed(self):
        stream = response()
        stream.iter_lines.side_effect = requests.ConnectionError("FAKE")
        self.manager.session.post.side_effect = [stream]
        with self.assertRaises(PlanError) as caught:
            self.client.generate("RULES", "QUESTION")
        self.assertEqual(caught.exception.code, "network_error")
        self.assertEqual(self.manager.session.post.call_count, 1)
        self.sleep.assert_not_called()

    def test_retry_after_parses_dates_and_rejects_invalid_values(self):
        deadline = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True)
        self.assertGreater(retry_after_seconds(deadline), 58)
        self.assertLessEqual(retry_after_seconds(deadline), 60)
        for value in (None, "bad value", "nan", "inf", "-1"):
            self.assertIsNone(retry_after_seconds(value))


if __name__ == "__main__":
    unittest.main()
