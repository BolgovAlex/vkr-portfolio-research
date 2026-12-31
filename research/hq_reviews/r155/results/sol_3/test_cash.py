"""Авторские проверки на вымышленных полугодовых множителях"""

from fractions import Fraction
from itertools import permutations
import unittest

from api import CUTOFFS, PAIRS, _max_violations, cash, minimum_share
from run import BOOKS, HISTORY_MONTHS, ORIGINS, Stop, report


def made_up_row(count=3, low=11):
    return {"x": (low,) * count + (16,) * (PAIRS - count),
            "y": (16,) * 43 + (18,) * 6, "den": 16**2}


class CashTests(unittest.TestCase):
    def test_artificial_months_and_cutoffs(self):
        row = made_up_row()
        self.assertEqual(row["x"][6:], row["y"][:-6])
        self.assertEqual(cash((row,)), {"10": (3,), "20": (0,)})
        self.assertEqual(cash((made_up_row(2),)), {"10": (2,), "20": (0,)})
        for level, cutoff in CUTOFFS.items():
            external = Fraction(int(level), 100)
            self.assertEqual(external + (1 - external) * cutoff, Fraction(3, 4))

    def test_exact_boundary_and_one_unit_short(self):
        # Приведение к float здесь потеряло бы границу или вызвало переполнение
        unit = 16 << 18000
        boundary = 11 * (unit // 16)
        y = (unit,) * PAIRS
        equal = {"x": (boundary,) * PAIRS, "y": y, "den": unit**2}
        smaller = {**equal, "x": (boundary - 1,) + equal["x"][1:]}
        self.assertEqual(cash((equal, smaller)), {"10": (49, 49), "20": (0, 1)})

    def test_two_pointer_matches_exhaustive_small_examples(self):
        examples = (
            ((8, 11, 12, 16), (12, 12, 16, 20)),
            ((11, 11, 12, 16), (16, 16, 17, 18)),
            ((18, 19, 20, 21), (16, 16, 16, 16)),
            ((4, 4, 4, 4), (16, 17, 17, 17)),
        )
        den = 16**2
        for x, y in examples:
            for cutoff in CUTOFFS.values():
                expected = max(
                    sum(Fraction(a * b, den) < cutoff for a, b in zip(x, p, strict=True))
                    for p in permutations(y)
                )
                self.assertEqual(_max_violations(x, y, den, cutoff), expected)

    def test_minimum_share_and_no_double_count(self):
        gross = Fraction(11, 16)
        self.assertEqual(minimum_share(Fraction(1, 4)), 0)
        self.assertEqual(minimum_share(Fraction(-1, 20)), 0)
        share = minimum_share(1 - gross)
        self.assertEqual(share, Fraction(1, 5))
        external = share * 100_000
        account = (1 - share) * 100_000 * gross
        self.assertEqual((external, account, external + account), (20_000, 55_000, 75_000))
        inside_cash = 8_000
        self.assertEqual(external + inside_cash + (account - inside_cash), 75_000)
        self.assertEqual(external + inside_cash + account, 83_000)

    def test_reports_only_book_counts(self):
        rows = tuple(
            {"t": t, **made_up_row(count=3 if i < 2 else 2, low=10 if i == 0 else 11)}
            for i, t in enumerate(range(HISTORY_MONTHS, HISTORY_MONTHS + ORIGINS))
        )
        report_data = report(dict.fromkeys(BOOKS, rows))
        self.assertEqual(report_data["following_year_status"], "UNKNOWN")
        self.assertEqual(list(report_data["books"]), list(BOOKS))
        for result in report_data["books"].values():
            self.assertEqual(result, dict(origins=199, protected_10=197,
                                          protected_20=198, not_protected_20=1))

    def test_refuses_missing_origins_and_invalid_margins(self):
        with self.assertRaises(Stop):
            report(dict.fromkeys(BOOKS, ()))
        original = made_up_row()
        for row in ({**original, "den": 0}, {**original, "x": (0,) * PAIRS},
                    {**original, "y": original["y"][:-1]},
                    {**original, "x": (1.0,) * PAIRS}):
            with self.assertRaises(ValueError):
                cash((row,))
