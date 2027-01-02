"""Авторские проверки минимальной мощности и точных свидетелей"""

from copy import deepcopy
from fractions import Fraction as Q
import unittest

from api import _counts, _target, concentration, feed, study


class ConcentrationTest(unittest.TestCase):
    def test_final_minima_and_witnesses(self):
        r = study()
        self.assertEqual(set(r), {"cases", "summary", "panel"})
        self.assertEqual(r["summary"]["status"], "OK")
        self.assertEqual(len(r["cases"]), 13)
        final = r["cases"][feed.FINAL]["pairs"]
        bm = final["B-M"]["targets"]["ORDER"]
        hm = final["H-M"]["targets"]["ORDER"]
        self.assertEqual(Q(bm["gap_usd"]), Q("4088.865711"))
        self.assertEqual(Q(bm["single_bp"]), Q(4088865711, 1152437))
        self.assertEqual(Q(bm["market"]["shift_bp"]), Q(4088865711, 4038850))
        self.assertEqual(Q(bm["counts"]["100"]["gap_bounds_usd"]["low"]), Q("3129.527111"))
        self.assertEqual([bm["counts"][key]["reverse"] for key in ("100","500","1000")], [None, 8, 4])
        self.assertEqual([hm["counts"][key]["reverse"] for key in ("100","500","1000")], [None, 6, 3])
        self.assertIsNone(final["H-M"]["targets"]["SCALE"]["market_bp"])

        src = feed.cases()[-1]
        gap, a = feed.linear(src, "B-M")
        example = bm["counts"]["500"]
        for name, count in (("touch_witness", 8), ("reverse_witness", 8)):
            w = example[name]
            changes = {issue: Q(bp) / 10000 for issue, bp in w["shifts_bp"].items()}
            self.assertEqual(len(changes), count)
            self.assertTrue(all(0 < abs(shift) <= Q(1, 20) for shift in changes.values()))
            reached = Q(gap + sum(a[i] * shift for i, shift in changes.items()), feed.USD)
            self.assertEqual(reached, Q(w["gap_usd"]))
        self.assertEqual(Q(example["touch_witness"]["gap_usd"]), 0)
        self.assertEqual(Q(example["reverse_witness"]["gap_usd"]), Q("-45.371789"))

        panel = r["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 9))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual(panel["rows"][0], ["B-M / ORDER", "4 088,87", "3 548,02", "1 012,38",
                                            "нет / 8 / 4", "нет / 8 / 4"])

    def test_equal_loadings_exact_touch_and_price_floor(self):
        u = feed.USD
        equal = _target(u, {"Z": -100*u, "A": 100*u, "ZERO": 0}, {"Z": u, "A": u}, Q(1), True, True)
        row = equal["counts"]["100"]
        self.assertEqual((row["touch"], row["reverse"]), (1, 2))
        self.assertEqual(row["touch_witness"], {"shifts_bp": {"A": "-100"}, "gap_usd": "0"})
        self.assertEqual(row["reverse_witness"]["shifts_bp"], {"A": "-100", "Z": "100"})
        self.assertEqual(row["reverse_witness"]["gap_usd"], "-1")
        self.assertEqual(equal["single"]["issue"], "A")
        self.assertEqual(equal["market"]["reason"], "ZERO_SENSITIVITY")

        floor = _target(u, {"A": u}, {"A": u}, Q(1), True, False)
        self.assertEqual(floor["single_bp"], "10000")
        self.assertEqual(floor["single"]["touch_price_usd"], "0")
        self.assertFalse(floor["single"]["can_reverse_within_100pct"])
        counts = _counts(Q(u), [("A", Q(u))], (Q(0), Q(u)), 10000, True)
        self.assertEqual((counts["touch"], counts["reverse"], counts["reverse_reason"]),
                         (1, None, "TOUCH_ONLY_AT_LIMIT"))
        initial_tie = _target(0, {"A": 0}, {}, Q(1), True, False)["counts"]["100"]
        self.assertEqual(initial_tie["touch_witness"], {"shifts_bp": {}, "gap_usd": "0"})
        self.assertEqual(initial_tie["reverse_reason"], "INITIAL_TIE_NO_SIGN")

    def test_balance_error_stops_only_dependent_pairs(self):
        c = deepcopy(feed.cases()[-1])
        c["books"]["B"]["nav"] += 1
        result = concentration(c)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["pairs"]["B-M"]["targets"]["ORDER"]["reason"], "NAV_BALANCE")
        self.assertEqual(result["pairs"]["H-M"]["status"], "OK")


if __name__ == "__main__":
    unittest.main()
