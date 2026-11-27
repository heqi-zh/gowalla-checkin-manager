import gzip
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cleaning.pipeline import prepare


class CleaningTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.stage = self.work / "stage"

    def clean(self, rows):
        path = self.work / "签到.gz"
        with gzip.open(path, "wt", encoding="utf-8") as out:
            out.write("\n".join(rows) + ("\n" if rows else ""))
        return prepare(path, self.stage)

    def events(self):
        return [json.loads(row) for row in (self.stage / "quality.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_ordered_sharding_normalization_and_audit(self):
        first = "0\t2010-01-01T00:00:00Z\t0\t0\t10"
        duplicate = "0\t2010-01-01T08:00:00+08:00\t0.0\t-0\t010"
        rows = [first, duplicate, first[:-2] + "11", first[:-2] + "12",
                first.replace("00:00:00Z", "00:01:00Z"), first.replace("0\t2010", "1\t2010")]
        stats = self.clean(rows)
        self.assertEqual((stats["raw"], stats["valid"], stats["zero_raw"]), (6, 5, 6))
        self.assertEqual((stats["duplicates"], stats["ambiguous"], stats["ambiguous_rows"]), (1, 1, 3))
        self.assertEqual(stats["node_counts"], {"A": 4, "B": 1})
        duplicate_event = stats["samples"]["duplicates"][0]
        self.assertEqual(duplicate_event["first"], {"line": 1, "raw": first})
        self.assertEqual(duplicate_event["second"], {"line": 2, "raw": duplicate})
        self.assertEqual(len(self.events()), 9)
        self.assertEqual((self.stage / "b.tsv").read_text(encoding="utf-8").split("\t")[:3],
                         ["6", "1", "2010-01-01T00:00:00Z"])

    def test_reordered_users_and_spill(self):
        a = "1\t2010-01-01T00:00:00Z\t20\t40\t10"
        b = a.replace("1\t2010", "2\t2010")
        for limit in (40_000, 1):
            with self.subTest(limit=limit), patch("cleaning.pipeline.USER_CACHE_LIMIT", limit):
                rows = [a, a[:-2] + "11", b, a, a[:-2] + "12"]
                s = self.clean(rows)
                self.assertEqual((s["valid"], s["duplicates"], s["ambiguous"], s["ambiguous_rows"]),
                                 (4, 1, 1, 3))
                self.assertEqual(s["samples"]["duplicates"][0]["first"]["line"], 1)
                self.assertEqual(s["samples"]["ambiguous"][1]["second"]["line"], 5)

    def test_validates_fields_and_caps_only_display_samples(self):
        row = "2\t2010-01-01T00:00:00Z\t90\t180\t3"
        rows = [row, "", "1\t2", row.replace("T00:00:00Z", "T00:00:00"),
                row.replace("90", "91"), row.replace("180", "inf"), row.replace("180", "-181"),
                row.replace("90", "nan"), row.replace("2\t", "-1\t"),
                row.replace("180", "abc"), row.replace("180", "NaN"), row + "99999999999999999999"]
        s = self.clean(rows)
        self.assertEqual((s["raw"], s["valid"], s["invalid"]), (12, 1, 11))
        self.assertEqual(sum(s["invalid_reasons"].values()), 11)
        self.assertEqual(len(self.events()), 11)
        self.assertEqual(len(s["samples"]["invalid"]), 8)
        self.assertEqual(s["samples"]["invalid"][0]["line"], 2)
        self.assertEqual(s["raw"], s["valid"] + s["duplicates"] + s["invalid"])

    def test_exact_decimal_coordinates_on_memory_and_disk(self):
        for limit in (40_000, 1):
            with self.subTest(limit=limit), patch("cleaning.pipeline.USER_CACHE_LIMIT", limit):
                prefix = "1\t2010-01-01T00:00:00Z\t"
                suffix = "\t-12.000000000000000000000000000001\t10"
                a = prefix + "1.000000000000000000000000000001" + suffix
                b = prefix + "1.000000000000000000000000000002" + suffix
                equiv = prefix + "1.00000000000000000000000000000200" + suffix
                edge = prefix + "90.000000000000000000000000000001" + suffix
                s = self.clean([a, b, equiv, edge])
                self.assertEqual((s["valid"], s["duplicates"], s["invalid"]), (2, 1, 1))
                self.assertEqual(s["samples"]["duplicates"][0]["first"]["line"], 2)
                stored = (self.stage / "b.tsv").read_text(encoding="utf-8")
                self.assertIn("1.000000000000000000000000000001", stored)
                self.assertIn("1.000000000000000000000000000002", stored)
                self.assertIn("-12.000000000000000000000000000001", stored)

    def test_missing_field_is_invalid_even_when_other_four_match(self):
        fields = ["1", "2010-01-01T00:00:00Z", "20.1", "40.1", "10"]
        rows = ["\t".join(fields)]
        for idx in range(5):
            incomplete = fields[:]
            incomplete[idx] = " " if idx % 2 else ""
            rows.append("\t".join(incomplete))
        s = self.clean(rows)
        self.assertEqual((s["valid"], s["duplicates"], s["invalid"]), (1, 0, 5))
        self.assertEqual(len(s["invalid_reasons"]), 5)
        self.assertTrue(all("缺失或为空白" in r for r in s["invalid_reasons"]))
        self.assertEqual(s["samples"]["invalid"][0]["raw"], rows[1])

    def test_empty_source_replaces_old_outputs(self):
        self.clean(["1\t2010-01-01T00:00:00Z\t20\t40\t10"])
        s = self.clean([])
        self.assertEqual(s["raw"], 0)
        for filename in ("a.tsv", "b.tsv", "quality.jsonl"):
            self.assertEqual((self.stage / filename).stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
