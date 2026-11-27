"""网页 API 验证；使用构造数据，不写入真实数据库。"""

import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from service.server import Handler


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.summary = patch("service.server.read_summary", return_value={"batch": "example", "storage_mode":"full-replica"})
        self.summary.start()

    def tearDown(self):
        self.summary.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def fetch(self, path):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            conn.request("GET", path)
            result = conn.getresponse()
            return result.status, json.load(result)
        finally:
            conn.close()

    def test_user_zero_precision_and_next_page(self):
        row = {"user_id": 0, "location_id": 9007199254740999, "line_no": 11,
               "latitude": "34.1234567890123456", "longitude": "100.9",
               "checked_at": "2010-01-07T10:56:12Z"}
        with patch("service.server.query", return_value=[row.copy() for _ in range(26)]) as select:
            status, data = self.fetch("/api/query?uid=0&start=2010-01-07&page=2")
            self.assertEqual(status, 200)
            select.assert_called_once_with("A", "example", 0, "2010-01-07", "",
                                           limit=26, offset=25)
            self.assertEqual(data["node"], "A")
            self.assertEqual(len(data["rows"]), 25)
            self.assertTrue(data["has_more"])
            self.assertEqual(data["rows"][0]["location_id"], "9007199254740999")
            self.assertEqual(data["rows"][0]["latitude"], row["latitude"])

    def test_auto_falls_back_to_full_replica(self):
        with patch("service.server.query", side_effect=[RuntimeError("A offline"), []]):
            status, data = self.fetch("/api/query?uid=0")
            self.assertEqual((status, data["node"]), (200, "B"))

    def test_invalid_requests_do_not_query_database(self):
        with patch("service.server.query") as select:
            for params in ["uid=-1", "uid=hello", "uid=9&page=0",
                           "uid=1&start=2025-02-29", "uid=1&start=2024-10-01&end=2023-10-01"]:
                with self.subTest(params=params):
                    self.assertEqual(self.fetch("/api/query?" + params)[0], 400)
            select.assert_not_called()

    def test_odd_user_and_empty_result(self):
        with patch("service.server.query", return_value=[]):
            status, data = self.fetch("/api/query?uid=1&node=B")
            self.assertEqual((status, data["node"], data["rows"]), (200, "B", []))
            self.assertFalse(data["has_more"])


if __name__ == "__main__":
    unittest.main()
