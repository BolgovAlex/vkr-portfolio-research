from fractions import Fraction as Q
from itertools import product
import unittest

from api import feed, measure
from run import audit, report, sign_changes


def prepared(c, marks, q):
    source = dict(
        book="H", day="TEST", ready=True, history=(Q(1000),),
        c=c, e=Q(0), due=Q(3, 4), remaining=Q(3, 4),
        plans={0: dict(best=dict(q=q), simple=dict(q=q))},
    )
    return feed.prepare(source, marks)


class MeasureTests(unittest.TestCase):
    def test_isolated_issuer_is_worse_than_all_sales_short(self):
        z = (Q(99997, 100000000), Q(1, 50))
        target = (99, 0)
        p = dict(status="FULL", n=target)
        row = dict(z=z, m=(100, 2), e=Q(0), due=Q(3, 4), remaining=Q(3, 4), plans={"J": p})
        actual = measure(row, "J")
        self.assertEqual(actual, dict(signed=(-1, -2), sales=True, full=True, robust=False, failed=("issuer",)))
        self.assertEqual(feed.scores(row, (100, 0), short=False)["issuer"], -Q(1, 1000000))
        self.assertEqual(feed.scores(row, (100, 1), short=False)["issuer"], Q(1, 1000000))
        cases = [
            feed.scores(row, tuple(x + y for x, y in zip(target, missed, strict=True)), short=False)
            for missed in product((0, 1), repeat=2)
        ]
        self.assertEqual(feed.scores(row, target), {key: min(s[key] for s in cases) for key in feed.CHECKS})
        self.assertTrue(measure(row, "J", (98, 0))["robust"])

    def test_rounding_the_positions_preserves_direction_or_erases_it(self):
        c, q = (Q(19, 1000), Q(18, 1000)), (Q(21, 1000), Q(12, 1000))
        row = prepared(c, ((Q(10), "OK"),) * 2, q)
        measured = measure(row, "K")
        self.assertEqual(measured["signed"], (1, 0))
        self.assertEqual(tuple((b - a) // z for a, b, z in zip(c, q, row["z"], strict=True)), (0, -1))
        self.assertEqual(
            sign_changes(row, "K", measured["signed"]),
            dict(sale_disappears=True, buy_disappears=False, floor_change_differs=True),
        )

    def test_partial_and_unknown_coverage(self):
        p = prepared((Q(1, 50), Q(0)), ((Q(10), "OK"), (None, "NO_PATH")), (Q(1, 100), Q(1, 50)))
        self.assertEqual(p["plans"]["K"]["status"], "PARTIAL")
        self.assertEqual(measure(p, "K")["signed"], (-1, 0))
        u = prepared(
            (Q(1, 50),) * 3, ((None, "NO_PATH"), (None, "NO_PATH"), (None, "BASIS")), (Q(1, 100),) * 3
        )
        self.assertIsNone(measure(u, "K"))
        p_report = report([audit(p), audit(u)])
        self.assertEqual(p_report["primary"]["status"], "UNKNOWN")
        self.assertEqual(p_report["both_partial"]["denominator"], 1)
        self.assertEqual(p_report["unknown_reasons"], dict(NO_PATH=dict(states=1, months=1), BASIS=dict(states=1, months=1)))
        for status in ("STOP", "INACTIVE"):
            self.assertIsNone(measure({"plans": {"J": {"status": status}}}, "J"))

    def test_sales_cannot_finance_a_current_purchase(self):
        row = prepared((Q(1, 5), Q(0)), ((Q(10), "OK"),) * 2, (Q(2, 25), Q(3, 50)))
        row["e"] = Q(4, 5)
        result = measure(row, "K")
        self.assertEqual(result["failed"], ("free",))
        self.assertFalse(result["full"])
        self.assertTrue(audit(row)["details"]["K"]["rescued"])


if __name__ == "__main__":
    unittest.main()
