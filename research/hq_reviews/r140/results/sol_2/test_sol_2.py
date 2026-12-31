"""Учебные проверки границы цели, кассы и класса допуска"""

import sys
import unittest
from fractions import Fraction as F
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r140 import feed
from r140.results.sol_2 import run, study
from r140.results.sol_2.api import Invalid, classify


def example(c, e, w, p, *, after=None, end=feed.STRICT_END):
    s = dict(feed.previous.candidate(c, e, w, p), day="2000-01-02", end=end, ready=True)
    if after is not None:
        s["target"] = after
        s["delta"] = tuple(y - x if x is not None else 0 for x, y in zip(s["before"], after, strict=True))
    return feed.prepare(s)


class Sol2Tests(unittest.TestCase):
    def test_exact_goal_touch_is_partial_even_with_a_frozen_holding(self):
        t = example(("0.12", 0, "0.03"), "0.07", ("0.09", "0.05", "0.04"), (1000, 1000, None),
                    after=(8, 5, None))
        self.assertEqual(t["amounts"], (4,))
        self.assertFalse(feed.permit(t, (4,), "strict"))
        self.assertTrue(feed.permit(t, (1,), "strict"))
        self.assertEqual(t["goals"][0], t["unit"][0])
        self.assertFalse(feed.permit(t, (2,), "strict"))
        self.assertEqual(classify(t, "strict"), dict(phase="PARTIAL", max_count=1))
        self.assertEqual(study.observe(t).classes["strict"], classify(t, "strict"))

    def test_removing_the_goal_changes_full_to_now(self):
        t = example(("0.08", 0), 0, ("0.02", "0.08"), (20, 10))
        cases = study.observe(t).classes
        self.assertEqual(cases["strict"], dict(phase="FULL", max_count=0))
        self.assertEqual(cases["risk"], dict(phase="NOW", max_count=sum(t["amounts"])))
        self.assertFalse(study.extreme_permit(t, (1,), "strict"))
        self.assertTrue(study.extreme_permit(t, (1,), "risk"))

    def test_cheapest_allowed_shares_maximize_integer_count(self):
        t = dict(kind="MIXED", amounts=(2, 3, 2), unit=(F(3, 100), F(2, 100), F(2, 100)),
                 individual=(F(1), F(1), F(1)), goals=(F(1), F(1), F(1)), basket=F(6, 100))
        choices = product(*(range(n + 1) for n in t["amounts"]))
        maximum = max(sum(r) for r in choices if feed.permit(t, r, "strict"))
        self.assertEqual(maximum, 3)
        self.assertEqual(classify(t, "strict"), dict(phase="PARTIAL", max_count=maximum))

    def test_formula_mismatch_stops_the_dependent_result(self):
        t = example(("0.08", 0), 0, ("0.02", "0.08"), (20, 10))
        with self.assertRaisesRegex(Invalid, "^EXTREME_MISMATCH$"):
            study.observe(dict(t, goals=(F(1, 10),)))

    def test_immediate_admission_does_not_count_as_partial(self):
        now = example(("0.08", 0), 0, ("0.09", "0.05"), (1000, 1000), after=(7, 5))
        case = study.observe(now)
        self.assertEqual(case.classes["strict"], dict(phase="NOW", max_count=1))
        late_stop = example(("0.04", 0), 0, (0, "0.02"), (None, 20), end="2021-12-31")
        data = run.build([case, study.observe(late_stop)], None)
        self.assertEqual(data["primary"], dict(status="NO_PARTIAL", mixed=1, now=1, partial=0, full=0))
        self.assertEqual(data["scope"], dict(signals=2, strict_signals=1, strict_mixed=1, late_mixed=0))
        self.assertEqual(data["packages"][1]["stop"], 1)


if __name__ == "__main__":
    unittest.main()
