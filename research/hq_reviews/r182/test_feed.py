"""Контроль общих агрегатов без извлечения сведений по выпуску"""

from dataclasses import replace
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r182 import feed


class Coverage(unittest.TestCase):
    def test_scopes_and_totals(self):
        cases = feed.cases()
        self.assertEqual([x.key for x in cases], list("HBME"))
        self.assertEqual(sum(b.scopes["ALL"].counts["targets"] for b in cases), 7393)
        self.assertEqual(sum(b.scopes["STRICT"].n for b in cases), 432)
        self.assertEqual(
            [b.scopes["ALL"].counts["zero"] for b in cases], [475, 408, 436, 0]
        )
        self.assertEqual(cases[0].parts["C"], D("86.776078"))

    def test_rounding_is_not_a_zero_count(self):
        s = feed.book("B").scopes["FLAT"]
        self.assertGreater(s.counts["zero"], 0)
        self.assertEqual(s.pct["zero_of_all_target_budget"], D(0))

    def test_bad_balance_and_relabel(self):
        b = feed.book("H")
        for changed in (
            dict(b.parts, P=D(0)),
            dict(b.parts, P=b.parts["C"], C=b.parts["P"]),
        ):
            with self.assertRaises(ValueError):
                feed.check(replace(b, parts=changed))


if __name__ == "__main__":
    unittest.main()
