"""Основной ответ и риски ошибочного вывода при сборке"""

from pathlib import Path
import sys, unittest
from copy import deepcopy

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r215.acceptance import joint as j


class History(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.primary, cls.flat = j.feed.cases()
        cls.parts = [
            f()["cases"]["STRICT"]
            for f in (j.evidence, j.decision, j.paths, j.money, j.execution)
        ]

    def test_outcome(self):
        main = j.combine(self.primary, self.parts)
        self.assertEqual(
            round(j.D(main["pairs"]["B-M"]["delta_usd"]), 2), j.D("-77227.09")
        )
        self.assertEqual(main["pairs"]["H-M"]["failed_criteria"], ["growth"])
        be = main["pairs"]["B-E"]
        self.assertEqual((be["dd_status"], be["sparse_dd_status"]), ("PASS", "FAIL"))
        self.assertTrue(all(v["failed_criteria"] for v in main["pairs"].values()))

    def test_overlapping_windows(self):
        with self.assertRaisesRegex(ValueError, "горизонт"):
            j.combine(self.flat, self.parts)

    def test_no_direct_interval(self):
        parts = deepcopy(self.parts)
        parts[0]["pairs"]["B-M"]["blocks"]["6"]["direct_status"] = "OK"
        with self.assertRaisesRegex(ValueError, "интервала"):
            j.combine(self.primary, parts)

    def test_cents(self):
        parts = deepcopy(self.parts)
        parts[3]["pairs"]["B-M"]["fee_usd"] = "-990.85"
        with self.assertRaisesRegex(ValueError, "показатели"):
            j.combine(self.primary, parts)


if __name__ == "__main__":
    unittest.main()
