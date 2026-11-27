import os
import tempfile
import unittest
import uuid
from pathlib import Path

from storage import db


class RoutingTests(unittest.TestCase):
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

    def test_identical_full_replicas(self):
        self.tsv.write_text("1\t22\t2010-01-01T00:00:00Z\t30.5\t110.0\t27\n"
                            "2\t23\t2010-01-02T23:59:59Z\t31.5\t111.0\t28\n")
        for node in ("A", "B"):
            db.load(node, self.batch, self.tsv)
            self.assertEqual(db.count(node, self.batch), 2)
            for uid in (22, 23):
                self.assertEqual(db.query(node,self.batch,uid)[0]["user_id"], uid)
        self.assertEqual(db.fingerprint("A", self.batch), db.fingerprint("B", self.batch))
        db._sql("B",[f"UPDATE {db._table(self.batch)} SET location_id=99 WHERE line_no=1"])
        self.assertNotEqual(db.fingerprint("A", self.batch), db.fingerprint("B", self.batch))

    def test_coordinate_and_time_precision(self):
        coordinate = "30.12345678901234567890123456789"
        self.tsv.write_text(f"1\t22\t2010-01-01T00:00:00Z\t{coordinate}\t110\t1\n"
                            f"2\t22\t2010-01-01T00:00:00.120040Z\t{coordinate}\t110\t2\n")
        db.load("A", self.batch, self.tsv)
        rows = db.query("A", self.batch, 22, None, None)
        self.assertEqual([row["line_no"] for row in rows], [2, 1])
        self.assertEqual(rows[0]["checked_at"], "2010-01-01T00:00:00.12004Z")
        self.assertEqual(rows[0]["latitude"], coordinate)

    def test_invalid_row_rolls_back_whole_batch(self):
        self.tsv.write_text("1\t22\t2010-01-01T00:00:00Z\t30\t110\t27\n"
                            "2\t23\t2010-01-02T00:00:00Z\t130\t110\t27\n")
        with self.assertRaises(RuntimeError):
            db.load("A", self.batch, self.tsv)
        self.tsv.write_text("")
        db.load("A", self.batch, self.tsv)
        self.assertEqual(db.count("A", self.batch), 0)
        self.assertIsNone(db.example("A", self.batch))
