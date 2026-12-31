from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r149 import feed
from r149.results.sol_4 import api, run


ZERO = Q(0)


def position(c, q, e=ZERO, due=ZERO, remaining=ZERO, simple=None):
    row = dict(c=c, e=e, due=due, remaining=remaining)
    row["plans"] = {0: dict(
        best=feed.point(row, q, 0),
        simple=feed.point(row, q if simple is None else simple, 0),
    )}
    return row


def settled_point(row, q):
    # Остаток обязательных выходов - отдельная бумага, ее исходная позиция равна e
    state = dict(row, c=(*row["c"], row["e"]), e=ZERO)
    return feed.point(state, q, 0)


def corners(row, x):
    q = (*row["plans"][0]["best"]["q"], ZERO)
    held = (*row["c"], row["e"])
    extremes = [
        (c, t) if t > c else (t, t + x * (c - t))
        for t, c in zip(q, held, strict=True)
    ]
    for actual in product(*extremes):
        plan = settled_point(row, actual)
        yield plan["free"], *plan["margins"]


class Limits(unittest.TestCase):
    def test_selective_sale_beats_proportional_stress(self):
        row = position((Q(15, 100),), (Q(9, 100),), e=Q(2, 5), due=Q(3, 4), remaining=Q(3, 4))
        answer = api.tolerance(row, "J")
        self.assertEqual(answer, dict(x=Q(9954, 59994), binding=["NAME_LIMIT"]))

        share = Q(83, 500)
        selective = settled_point(row, (Q(9996, 100000), ZERO))
        proportional = settled_point(row, (Q(9996, 100000), share * row["e"]))
        self.assertEqual(selective["margins"][2], Q(-5004, 10**9))
        self.assertEqual(proportional["margins"][2], Q(1636, 10**9))
        trial = run._trial(api, row, "J")
        self.assertLess(answer["x"], share)
        self.assertGreater(trial["proportional"], share)

        x = answer["x"]
        self.assertEqual(min(map(min, corners(row, x))), 0)
        self.assertLess(min(map(min, corners(row, x + Q(1, 10**12)))), 0)

    def test_both_deadlines_with_any_buy_fills_and_separate_exits(self):
        c = (Q(11, 100), Q(7, 100), ZERO)
        q = (Q(5, 100), Q(5, 100), Q(6, 100))
        e = Q(6, 100)
        x = Q(1, 4)
        row = position(c, q, e=e)
        worst = settled_point(row, (Q(65, 1000), Q(55, 1000), q[-1], Q(15, 1000)))
        d1, d2, *_ = worst["margins"]
        row = position(c, q, e=e, due=d1, remaining=d2)

        self.assertEqual(api.tolerance(row, "J"), dict(x=x, binding=["D1", "D2"]))
        self.assertEqual(min(map(min, corners(row, x))), 0)
        self.assertLess(min(map(min, corners(row, x + Q(1, 10**12)))), 0)

    def test_all_stock_limit_has_its_own_worst_case(self):
        c = (Q(9, 100),) * 10
        q = (Q(78, 1000),) * 10
        row = position(c, q)
        x = Q(19904, 119904)
        self.assertEqual(api.tolerance(row, "J"), dict(x=x, binding=["STOCK_LIMIT"]))
        middle = settled_point(row, tuple(t + x * (p - t) for t, p in zip(q, c, strict=True)) + (ZERO,))
        self.assertEqual(middle["margins"][3], 0)

    def test_no_sales_and_touch_at_one(self):
        row = position((Q(1, 10),), (ZERO,), simple=(Q(1, 10),))
        self.assertEqual(api.tolerance(row, "J"), dict(x=Q(1), binding=["NAME_LIMIT"]))
        self.assertEqual(api.tolerance(row, "K"), dict(x=Q(1), binding=[]))
        self.assertFalse(run._trial(api, row, "J")["no_sales"])
        self.assertTrue(run._trial(api, row, "K")["no_sales"])

    def test_zero_boundary_and_stop_are_distinct(self):
        row = position((), (), e=Q(1), due=Q(999, 1000))
        self.assertEqual(api.tolerance(row, "J"), dict(x=ZERO, binding=["D1"]))
        invalid = position((), (), e=Q(1), due=Q(999, 1000) + Q(1, 10**12))
        self.assertIsNone(api.tolerance(invalid, "J"))
        self.assertEqual(run._trial(api, invalid, "J"), dict(stop="FULL_FILL_STOP", causes=["D1"]))
        self.assertIsNone(api.tolerance({"plans": {0: None}}, "K"))

    def test_cash_before_sales_checks_all_purchases(self):
        buy = Q(1, 20)
        e = 1 - Q(1001, 1000) * buy
        row = position((ZERO,), (buy,), e=e)
        ans = api.tolerance(row, "K")
        self.assertGreater(ans["x"], 0)
        self.assertNotIn("CASH", ans["binding"])
        invalid = position((ZERO,), (buy,), e=e + Q(1, 10**12))
        self.assertEqual(run._trial(api, invalid, "K"), dict(stop="FULL_FILL_STOP", causes=["CASH"]))

    def test_count_only_summary_preserves_threshold_and_tie(self):
        panel = run._panel(api)
        row = position((Q(1, 10),), (ZERO,), simple=(Q(1, 10),))
        run._count(panel, {arm: run._trial(api, row, arm) for arm in api.ARMS})
        self.assertEqual(panel["paired"], dict(comparable=1, same=1, j_higher=0, k_higher=0, stop=0))
        self.assertEqual(panel["arms"]["J"]["counts"]["x_one"], 1)
        self.assertEqual(panel["arms"]["K"]["counts"]["no_sales"], 1)
        self.assertTrue(all(type(n) is int for result in panel["arms"].values() for n in result["counts"].values()))


if __name__ == "__main__":
    unittest.main()
