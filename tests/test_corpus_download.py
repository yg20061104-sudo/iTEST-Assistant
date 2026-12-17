import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from scripts.fetch_cet_corpus import fetch_one


class CorpusDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.data = b"Complete public test document"
        self.item = {"path": "2020/paper.pdf", "size": len(self.data),
                     "sha": hashlib.sha1(f"blob {len(self.data)}\0".encode() + self.data).hexdigest(),
                     "url": "https://example.invalid/paper.pdf"}

    def tearDown(self):
        self.temporary.cleanup()

    def result(self, data, status=200, headers=None):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.headers = headers or {}
        response.iter_content.return_value = [data]
        return response

    @patch("scripts.fetch_cet_corpus.requests.Session")
    def test_valid_cached_document_does_not_download(self, sessions):
        path = self.root / self.item["path"]
        path.parent.mkdir()
        path.write_bytes(self.data)
        self.assertEqual(fetch_one(self.item, self.root)["status"], "cached")
        sessions.assert_not_called()

    @patch("scripts.fetch_cet_corpus.requests.Session")
    def test_partial_file_resumes_and_checks_full_hash(self, sessions):
        path = self.root / self.item["path"]
        path.parent.mkdir()
        path.with_name(path.name + ".part").write_bytes(self.data[:8])
        session = sessions.return_value.__enter__.return_value
        session.get.return_value = self.result(self.data[8:], 206, {"Content-Range": f"bytes 8-{len(self.data)-1}/{len(self.data)}"})
        self.assertEqual(fetch_one(self.item, self.root)["status"], "downloaded")
        self.assertEqual(path.read_bytes(), self.data)
        self.assertEqual(session.get.call_args.kwargs["headers"], {"Range": "bytes=8-"})

    @patch("scripts.fetch_cet_corpus.requests.Session")
    def test_server_ignoring_range_replaces_instead_of_appending(self, sessions):
        path = self.root / self.item["path"]
        path.parent.mkdir()
        path.with_name(path.name + ".part").write_bytes(self.data[:8])
        sessions.return_value.__enter__.return_value.get.return_value = self.result(self.data)
        self.assertEqual(fetch_one(self.item, self.root)["status"], "downloaded")
        self.assertEqual(path.read_bytes(), self.data)

    @patch("scripts.fetch_cet_corpus.time.sleep")
    @patch("scripts.fetch_cet_corpus.requests.Session")
    def test_bad_hash_and_path_traversal_are_rejected(self, sessions, sleep):
        sessions.return_value.__enter__.return_value.get.side_effect = [self.result(b"x" * len(self.data)) for _ in range(5)]
        self.assertEqual(fetch_one(self.item, self.root)["status"], "failed")
        self.assertFalse((self.root / self.item["path"]).exists())
        with self.assertRaises(ValueError):
            fetch_one(dict(self.item, path="../outside.pdf"), self.root)


if __name__ == "__main__":
    unittest.main()
