from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r166 import feed
from api import _common_pass, _measure, stress


def prepared(book, m, z, w, e, frozen):
    row = feed.account(m, z, w, e, frozen)
    return dict(row, book=book, plans={bp: feed.package(row, bp) for bp in feed.BPS})


def at_corner(row, plan, mode, notionals, shifts):
    marks = [u * (1 + r) for u, r in zip(notionals, shifts, strict=True)]
    capital = plan["B"] + sum(u * r for u, r in zip(notionals, shifts, strict=True))
    cash_adjustment = row["U"] - sum(notionals)
    return (
        min(plan["before"], plan["after"]) + cash_adjustment >= 0
        and all(
            q * z <= w * capital
            for q, z, w in zip(plan["q"], row["z"], row["w"], strict=True)
        )
        and plan["K"] + sum(marks) <= feed.STOCK * capital
        and all(
            value <= (goal if mode == "TARGET" else feed.ISSUE) * capital
            for value, (_, goal) in zip(marks, row["frozen"], strict=True)
        )
    )


class StressTest(unittest.TestCase):
    def test_paired_transitions_do_not_cancel(self):
        rows = [
            prepared("H", (m,), (Q(997, 10000),), (Q(1, 10),), 0, ((Q(1, 20), Q(3, 50)),))
            for m in (0, 1)
        ]
        result, comparison = _measure(iter(rows))
        self.assertEqual(stress(rows), result)
        for mode in feed.MODES:
            self.assertEqual(result["H"][mode]["0"], {
                "n": 2, "passed": 2, "actions": 1, "buys": 0, "lost": 0,
                "rebuilt": 1, "gained": 1, "dropped": 1,
            })
            self.assertEqual(comparison["H"][mode]["0"]["lots_changed"], 2)
            self.assertEqual(comparison["H"][mode]["0"]["rebuilt_buys"], 1)
            self.assertEqual(result["H"][mode]["100"]["gained"], 0)
            self.assertEqual(result["H"][mode]["100"]["dropped"], 0)

    def test_both_common_directions_miss_failure_at_a_mixed_corner(self):
        row = prepared(
            "M", (0,), (Q(1, 50),), (Q(1, 25),), 0,
            ((Q(1981, 20000), Q(1, 10)), (Q(2, 25), Q(1, 10))),
        )
        plan = row["plans"][100]
        h = Q(1, 100)
        limits = tuple(c for c, _ in row["frozen"])
        corners = list(product(*((0, c) for c in limits)))
        for mode in feed.MODES:
            for r in (h, -h):
                allowed = all(at_corner(row, plan, mode, u, (r, r)) for u in corners)
                self.assertTrue(allowed)
                self.assertEqual(_common_pass(row, plan, mode, r), allowed)
            self.assertFalse(at_corner(row, plan, mode, limits, (h, -h)))
            self.assertEqual(feed.failures(row, plan, mode, 100), {"frozen"})
        self.assertEqual(plan["P"], Q(1, 50))
        self.assertEqual(plan["B"], Q(99998, 100000))
        self.assertEqual(row["cash"], Q(82095, 100000))
        result, comparison = _measure([row])
        self.assertEqual(result["M"]["LIMIT"]["100"]["lost"], 1)
        self.assertEqual(result["M"]["LIMIT"]["100"]["buys"], 0)
        self.assertEqual(comparison["M"]["LIMIT"]["100"]["up_false"], 1)
        self.assertEqual(comparison["M"]["LIMIT"]["100"]["both_false"], 1)

    def test_touch_is_allowed_and_an_external_exit_alone_is_not_an_action(self):
        row = prepared("B", (), (), (), Q(1, 10), ((Q(9999, 100900), 0),))
        plan = row["plans"][100]
        self.assertEqual(feed.radius(row, plan, "LIMIT"), Q(1, 100))
        self.assertIsNone(feed.radius(row, plan, "TARGET"))
        limit = stress([row])["B"]["LIMIT"]
        self.assertEqual(limit["100"]["passed"], 1)
        self.assertEqual(limit["100"]["actions"], 0)
        self.assertEqual(limit["500"]["lost"], 1)


if __name__ == "__main__":
    unittest.main()
