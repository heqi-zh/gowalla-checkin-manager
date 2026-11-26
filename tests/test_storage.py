import os
import tempfile
import unittest
import uuid
from pathlib import Path

from storage import db
from storage.routing import node_for


class RoutingTests(unittest.TestCase):
    def test_shard_key(self):
        self.assertEqual(node_for(0), "A")
        self.assertEqual(node_for("123"), "B")
        for invalid in (-1, "3.1", "1 OR 1=1", True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                node_for(invalid)

    def test_invalid_batch_name(self):
        with self.assertRaises(ValueError):
            db.drop("A", "postgres")


@unittest.skipUnless(os.environ.get("GOWALLA_TEST_DB") == "1",
                     "先启动作业两个节点，再设置 GOWALLA_TEST_DB=1 运行集成测试")
class NodeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.batch = "b_" + uuid.uuid4().hex
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for node in ("A", "B"):
            self.addCleanup(db.drop, node, self.batch)
        self.tsv = Path(self.temp.name) / "rows.tsv"

    def test_query_each_shard(self):
        self.tsv.write_text("1\t22\t2010-01-01T00:00:00Z\t30.5\t110.0\t27\n"
                            "2\t22\t2010-01-02T23:59:59Z\t30.5\t110.0\t28\n")
        db.load("A", self.batch, self.tsv)
        self.tsv.write_text("3\t23\t2010-01-03T00:00:00Z\t31.5\t111.0\t27\n")
        db.load("B", self.batch, self.tsv)
        self.assertEqual([db.count(node, self.batch) for node in ("A", "B")], [2, 1])
        self.assertEqual(db.example("B", self.batch), 23)
        result = db.query("A", self.batch, 22, "2010-01-02", "2010-01-02")
        self.assertEqual(result, [{"line_no": 2, "user_id": 22, "checked_at": "2010-01-02T23:59:59Z",
                                   "latitude": "30.5", "longitude": "110.0", "location_id": 28}])
        self.assertEqual(db.query("A", self.batch, 22, None, None, 1, 1)[0]["line_no"], 1)
        self.assertEqual(db.query("A", self.batch, 26, None, None), [])
        with self.assertRaises(ValueError):
            db.query("B", self.batch, 22, None, None)

    def test_coordinate_and_time_precision(self):
        coordinate = "30.12345678901234567890123456789"
        self.tsv.write_text(f"1\t22\t2010-01-01T00:00:00Z\t{coordinate}\t110\t1\n"
                            f"2\t22\t2010-01-01T00:00:00.120040Z\t{coordinate}\t110\t2\n")
        db.load("A", self.batch, self.tsv)
        rows = db.query("A", self.batch, 22, None, None)
        self.assertEqual([row["line_no"] for row in rows], [2, 1])
        self.assertEqual(rows[0]["checked_at"], "2010-01-01T00:00:00.12004Z")
        self.assertEqual(rows[0]["latitude"], coordinate)

    def test_misrouted_row_rolls_back_whole_batch(self):
        self.tsv.write_text("1\t22\t2010-01-01T00:00:00Z\t30\t110\t27\n"
                            "2\t23\t2010-01-02T00:00:00Z\t30\t110\t27\n")
        with self.assertRaises(RuntimeError):
            db.load("A", self.batch, self.tsv)
        self.tsv.write_text("")
        db.load("A", self.batch, self.tsv)
        self.assertEqual(db.count("A", self.batch), 0)
        self.assertIsNone(db.example("A", self.batch))
