import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import requests
from parsel import Selector

from core.audio_resources import AudioResourceError, fetch_audio, parse_audio_resources
from core.itest_core import ITest, ITestError


PAGE = "https://itestcloud.unipus.cn/utest/answer/index?token=FAKE"
MP3 = "https://itestres.unipus.cn/audio/question.mp3"


def response(status=200, body=b"ID3fake-test-audio", content_type="audio/mpeg"):
    result = MagicMock()
    result.__enter__.return_value = result
    result.status_code = status
    result.headers = {"Content-Type": content_type}
    result.content = body
    return result


class ResourceParsingTests(unittest.TestCase):
    def test_playback_markers_never_become_urls(self):
        raw = json.dumps([MP3, "2", 2, "1.5", "", None, MP3])
        self.assertEqual(parse_audio_resources([raw], PAGE), [MP3, MP3])

    def test_numbered_mapping_uses_values_instead_of_keys(self):
        raw = json.dumps({"2": [MP3, "2"], "3": ["//cdn.example.invalid/next.mp3"]})
        self.assertEqual(parse_audio_resources([raw], PAGE), [MP3, "https://cdn.example.invalid/next.mp3"])

    def test_relative_paths_resolve_against_actual_page(self):
        raw = json.dumps(["../audio/a.mp3?sig=FAKE", "/audio/b.wav", {"url": MP3, "id": "2"}])
        self.assertEqual(parse_audio_resources([raw], PAGE), [
            "https://itestcloud.unipus.cn/utest/audio/a.mp3?sig=FAKE",
            "https://itestcloud.unipus.cn/audio/b.wav", MP3])

    def test_unknown_or_incomplete_resources_stop_instead_of_disappearing(self):
        for raw in ('["2"]', '["not-a-resource"]', '{"unexpected": "value"}',
                    '["javascript:alert(1)"]', '"not-a-list"', 'broken json'):
            with self.subTest(raw=raw), self.assertRaises(AudioResourceError):
                parse_audio_resources([raw], PAGE)
        self.assertEqual(parse_audio_resources([], PAGE), [])
        self.assertEqual(parse_audio_resources(["[]"], PAGE), [])


class AudioDownloadTests(unittest.TestCase):
    def fetch(self, http, wait=None, check=None):
        return fetch_audio(http, MP3, {"Referer": PAGE}, check or Mock(), wait or Mock())

    def test_transient_gateway_failure_retries_with_headers_and_timeout(self):
        http, wait = Mock(), Mock()
        http.get.side_effect = [response(502), response()]
        self.assertEqual(self.fetch(http, wait=wait), b"ID3fake-test-audio")
        self.assertEqual(http.get.call_count, 2)
        self.assertEqual(http.get.call_args.kwargs["headers"]["Referer"], PAGE)
        self.assertEqual(http.get.call_args.kwargs["timeout"], (15, 45))
        wait.assert_called_once_with(0.5)

    def test_persistent_gateway_failure_stops_after_three_attempts(self):
        http = Mock()
        http.get.side_effect = [response(502), response(502), response(502)]
        with self.assertRaisesRegex(AudioResourceError, "HTTP 502"):
            self.fetch(http)
        self.assertEqual(http.get.call_count, 3)

    def test_html_error_and_empty_audio_are_never_accepted(self):
        for item in (response(body=b"<html>login</html>", content_type="text/html"),
                     response(body=b"<!doctype html><html>error</html>", content_type="application/octet-stream"),
                     response(body=b"")):
            with self.subTest(), self.assertRaises(AudioResourceError):
                self.fetch(Mock(get=Mock(return_value=item)))

    def test_auth_failure_does_not_retry(self):
        http = Mock(get=Mock(return_value=response(403)))
        with self.assertRaisesRegex(AudioResourceError, "HTTP 403"):
            self.fetch(http)
        http.get.assert_called_once()

    def test_network_failure_is_bounded_and_does_not_expose_signed_url(self):
        http = Mock()
        http.get.side_effect = requests.ConnectionError("secret query should not appear")
        with self.assertRaises(AudioResourceError) as caught:
            self.fetch(http)
        self.assertEqual(http.get.call_count, 3)
        self.assertNotIn("secret", str(caught.exception))

    def test_cancellation_prevents_request(self):
        http = Mock()
        with self.assertRaisesRegex(ITestError, "stopped"):
            self.fetch(http, check=Mock(side_effect=ITestError("stopped")))
        http.get.assert_not_called()

    def test_download_integration_skips_marker_and_does_not_refresh_browser(self):
        task = ITest.__new__(ITest)
        task.cancel_event = None
        http = Mock(get=Mock(side_effect=[response(), response()]))
        sections = Selector(text='<div class="itest-hear-reslist">' + json.dumps([MP3, "2", MP3]) + '</div>')
        task.session = SimpleNamespace(session=http, headers={"User-Agent": "test-agent"},
            get_current_url=lambda: PAGE, get_element_selector=lambda css: sections,
            selenium_cookies_to_session=Mock(), get=Mock())
        with tempfile.TemporaryDirectory() as temporary:
            paths = task.download_mp3(Path(temporary) / "audio")
            self.assertEqual(len(paths), 2)
            self.assertTrue(all(path.read_bytes() == b"ID3fake-test-audio" for path in paths))
        task.session.get.assert_not_called()
        task.session.selenium_cookies_to_session.assert_called_once()
        self.assertEqual([call.args[0] for call in http.get.call_args_list], [MP3, MP3])

    def test_download_failure_never_invokes_model(self):
        task = ITest.__new__(ITest)
        task.download_mp3 = Mock(side_effect=ITestError("audio failed"))
        task.ai_client = Mock()
        with self.assertRaises(ITestError):
            task.ai_get_ans()
        task.ai_client.write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
