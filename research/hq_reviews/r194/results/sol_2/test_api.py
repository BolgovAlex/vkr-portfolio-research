import sys
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import recovery
from r194 import feed


def example(capitals, pauses=()):
    left = []
    right = []
    ready = months = 0
    for i, capital in enumerate(capitals):
        next_months = 12 * i if i <= 22 else 270
        if i not in pauses:
            ready += next_months - months
        months = next_months
        day = f"{1996 + i}-12-31" if i <= 22 else "2019-06-28"
        left.append(feed.Mark(day, months, ready, Fraction(capital), Fraction(0)))
        right.append(replace(left[-1], nav=Fraction(100)))
    return tuple(left), tuple(right)


class RecoveryTests(unittest.TestCase):
    def test_return_to_tie_is_not_first_strict_win(self):
        capitals = [100, 100, 80, 80, 100, 90] + [120] * 16 + [80, 120]
        result = recovery(*example(capitals))
        first = result["starts"][0]
        self.assertEqual(len(result["starts"]), 22)
        self.assertEqual((first["first_loss"], first["first_recovery"], first["first_win"]), (2, 4, 6))
        self.assertEqual(first["last_loss"], 22)
        self.assertEqual(first["recovery_wait"], {"months": 24, "ready": 24, "censored": False})
        self.assertFalse(first["win_sustained"])
        self.assertEqual(len(result["extended"]["starts"]), 23)

    def test_peak_plateau_keeps_first_and_june_closes_on_equality(self):
        capitals = [100, 100, 80, 80, 100, 90] + [120] * 16 + [80, 120]
        result = recovery(*example(capitals))
        first, second, deepest = result["episodes"]
        self.assertEqual((first["peak"], first["trough"], first["recovered"]), (0, 2, 4))
        self.assertEqual(second["peak"], 4)
        self.assertEqual((deepest["peak"], deepest["trough"], deepest["depth"]), (6, 22, Fraction(1, 3)))
        self.assertIsNone(deepest["recovered"])
        self.assertTrue(deepest["censored"])
        self.assertEqual(deepest["since_first_below"]["months"], 0)
        june = result["extended"]["deepest"]
        self.assertEqual(june["recovered"], 23)
        self.assertEqual(june["since_first_below"]["months"], 6)
        i5 = result["extended"]["starts"][5]
        self.assertEqual((i5["first_win"], i5["first_loss"], i5["first_recovery"]), (6, 22, 23))
        self.assertEqual(result["extended"]["changes_on_common_starts"]["new_first_recoveries"],
                         list(range(5, 22)))

    def test_no_loss_is_distinct_from_no_win_and_pauses_keep_calendar_time(self):
        capitals = [100] * 23 + [110]
        result = recovery(*example(capitals, pauses=(1, 2)))
        self.assertIsNone(result["deepest"])
        first = result["starts"][0]
        self.assertIsNone(first["first_win"])
        self.assertEqual(first["recovery_status"], "NO_LOSS")
        self.assertIsNone(first["recovery_wait"])
        self.assertEqual(first["first_win_wait"], {"months": 264, "ready": 240, "censored": True})
        self.assertEqual(result["pauses"]["tied_without_ready"], 3)
        self.assertEqual(result["extended"]["changes_on_common_starts"]["new_first_wins"],
                         list(range(22)))

    def test_fraction_comparison_keeps_tiny_strict_win(self):
        capitals = [100, 100 + Fraction(1, 10**50)] + [100] * 22
        first = recovery(*example(capitals))["starts"][0]
        self.assertEqual(first["first_win"], 1)
        self.assertFalse(first["win_sustained"])

    def test_stops_on_conflicting_date_and_nonpositive_capital(self):
        left, right = example([100] * 24)
        shifted = right[:5] + (replace(right[5], date="2001-12-30"),) + right[6:]
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            recovery(left, shifted)
        invalid = right[:5] + (replace(right[5], nav=Fraction(0)),) + right[6:]
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            recovery(left, invalid)


if __name__ == "__main__":
    unittest.main()
