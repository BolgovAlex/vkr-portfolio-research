import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r197 import feed
from r197.results.sol_1.api import order


def group(values):
    return tuple(
        feed.Outcome(1, f"{i}-12-31", f"{i+1}-12-31", 0 if a == b else 12, {"B": F(a), "H": F(b)})
        for i, (a, b) in enumerate(values, 1996)
    )


class OrderTest(unittest.TestCase):
    def test_equal_sorted_outcomes_can_reverse_the_same_dates(self):
        result = order(group([(90, 110), (110, 90), (100, 100)]), "B", "H")
        self.assertTrue(result["first"])
        self.assertTrue(result["equal_distributions"])
        self.assertFalse(result["paired"])
        self.assertEqual((result["first_supplement"], result["paired_supplement"]), ("0", "20"))
        self.assertEqual((result["rank"], result["start"]), (1, "1996-12-31"))
        self.assertEqual((result["wins"], result["ties"], result["losses"]), (1, 1, 1))
        self.assertEqual(result["rank_reassignments"], 2)

    def test_exact_ties_choose_first_witness_and_round_only_for_cents(self):
        tiny = F(1, 1_000_000)
        result = order(group([(100, 100 + tiny), (110, 110 + tiny)]), "B", "H")
        self.assertFalse(result["first"])
        self.assertFalse(result["paired"])
        self.assertEqual((result["rank"], result["start"]), (1, "1996-12-31"))
        self.assertEqual(result["first_supplement"], "1/1000000")
        self.assertEqual(result["paired_supplement"], "1/1000000")
        self.assertEqual((result["first_supplement_cents"], result["paired_supplement_cents"]), ("1", "1"))

    def test_empty_group_and_invalid_inputs(self):
        self.assertEqual(order((), "B", "H")["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP капитал$"):
            order(group([(0, 100)]), "B", "H")
        with self.assertRaisesRegex(ValueError, "^STOP даты$"):
            order(group([(100, 101), (101, 100)])[::-1], "B", "H")

    def test_published_primary_pair(self):
        rows, a, b = next((g, a, b) for key, g, a, b in feed.cases() if key == "B-H/1")
        result = order(rows, a, b)
        dates = {row.start: row.value for row in rows}
        first = dates["1999-12-31"]["H"] - dates["1998-12-31"]["B"]
        paired = dates["2010-12-31"]["H"] - dates["2010-12-31"]["B"]
        self.assertEqual(F(result["first_supplement"]), first)
        self.assertEqual(F(result["paired_supplement"]), paired)
        self.assertEqual((result["first_supplement_cents"], result["paired_supplement_cents"]),
                         ("1018078", "1076120"))
        self.assertEqual((result["rank"], result["start"]), (2, "2010-12-31"))
        self.assertEqual((result["wins"], result["ties"], result["losses"]), (7, 4, 11))
        self.assertEqual(result["paired_losses_at_first_supplement"], 3)


if __name__ == "__main__":
    unittest.main()
