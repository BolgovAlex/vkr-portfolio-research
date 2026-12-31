import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r137 import feed
from r137.results.sol_1 import run
from r137.results.sol_1.api import structure


def signal(e):
    c, w = (0.08, 0.0), (0.08, 0.08)
    return {
        "day": "1998-06-30", "end": "1998-07-31", "ready": True, "c": c, "e": e,
        "targets": dict.fromkeys(feed.RULES, w),
        "plans": {(name, mode): feed.construct(c, e, w, mode) for name, mode in run.KEYS},
    }


class StructureTests(unittest.TestCase):
    def test_equal_f_saves_one_buy_and_one_sale(self):
        s = signal(0.90)
        d = 0.02 / (1 + feed.BUY)
        radial = structure(s, "robust", "delayed", "radial")
        matched = structure(s, "robust", "delayed", "matched")
        retain = structure(s, "robust", "delayed", "retain")
        self.assertEqual(set(radial), {"kept", "bought", "forced", "voluntary", "turnover"})
        self.assertAlmostEqual(radial["kept"], d, places=14)
        self.assertAlmostEqual(radial["bought"], d, places=14)
        self.assertAlmostEqual(radial["voluntary"], 0.08 - d, places=14)
        self.assertAlmostEqual(matched["kept"], 2 * d, places=14)
        self.assertEqual(matched["bought"], 0)
        self.assertEqual(retain["kept"], 0.08)
        self.assertAlmostEqual(retain["bought"], d, places=14)
        checked = run.on_signal(s)
        pair = checked["pairs"]["robust", "delayed", "matched"]
        self.assertAlmostEqual(pair["gain_F"], 0, places=14)
        self.assertAlmostEqual(pair["save_turn"], 2 * d, places=14)
        self.assertAlmostEqual(pair["save_cost"], (feed.BUY + feed.SELL) * d, places=14)
        self.assertTrue(checked["cash"]["robust"]["cash_binding_with_extra_sales"])

    def test_zero_cash_can_retain_without_buying(self):
        data = run.on_signal(signal(0.92))
        radial = data["boxes"]["robust", "delayed", "radial"]
        retain = data["boxes"]["robust", "delayed", "retain"]
        self.assertEqual((radial["F"], radial["voluntary"], radial["liquidated"]), (0, 0.08, 1))
        self.assertEqual((retain["F"], retain["bought"], retain["voluntary"]), (0.08, 0, 0))
        self.assertIsNone(radial["hhi"])
        self.assertEqual(retain["hhi"], 1)

    def test_late_has_no_money_and_sparse_complements_are_hidden(self):
        s = {**signal(0.90), "end": "2021-12-31"}
        reported = run.report([run.on_signal(s)], {})
        for table in ("packages", "pairs", "cash"):
            late = [row for row in reported[table] if row["period"] == "LATE"]
            self.assertTrue(late)
            self.assertTrue(all(isinstance(value, (int, str)) for row in late for value in row.values()))
        publication = run.Publication(True, run.STRICT)
        self.assertEqual(publication.mean([1, 1, 1, 1, 1, 1]), 1)
        self.assertEqual(publication.mean([1, 1, 1, 1, 1, 2]), run.WITHHELD)


if __name__ == "__main__":
    unittest.main()
