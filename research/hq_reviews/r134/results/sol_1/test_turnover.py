import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r134.results.sol_1 import run, turnover as rule


def target(c, e, x):
    volume = e + rule.total(abs(a - b) for a, b in zip(c, x, strict=True))
    return {"c": c, "e": e, "x": x, "turnover": volume, "fee": rule.FEE * volume, "nav": 100000}


class MinimumTests(unittest.TestCase):
    def assert_witness(self, c, e, q, eps=rule.ZERO):
        answer = rule.minimum(c, e, q, eps=eps)
        x, a, t = answer["x"], answer["capital"], answer["minimum"]
        self.assertEqual(sum(x), q * a)
        self.assertTrue(all(0 <= v <= rule.NAME * a + eps for v in x))
        self.assertLessEqual(sum(x), rule.STOCK * a + eps)
        self.assertEqual(a, 1 - rule.FEE * t)
        self.assertEqual(e + sum(abs(v - p) for v, p in zip(x, c, strict=True)), t)
        return answer

    def test_cash_only_and_zero_turnover(self):
        old = (Q("0.04"), Q("0.08"))
        self.assertEqual(self.assert_witness(old, Q("0.06"), Q(0))["minimum"], Q("0.18"))
        self.assertEqual(self.assert_witness(old, Q(0), Q("0.12"))["minimum"], 0)
        self.assertEqual(self.assert_witness((), Q("0.16"), Q(0))["minimum"], Q("0.16"))

    def test_entry_and_forced_replacement(self):
        q = Q("0.08")
        entry = self.assert_witness((Q(0),), Q(0), q)
        self.assertEqual(entry["minimum"], q / (1 + rule.FEE * q))
        replacement = self.assert_witness((Q(0),), q, q)
        self.assertEqual(replacement["minimum"], 2 * q / (1 + rule.FEE * q))
        self.assertGreater(replacement["minimum"], q)

    def test_same_total_does_not_remove_cap_rebalancing(self):
        c = (Q("0.14"), Q("0.04"))
        result = self.assert_witness(c, Q(0), Q("0.18"))
        self.assertEqual(result["minimum"], Q("0.08") / (1 - rule.FEE * Q("0.02")))

    def test_exact_capacity_and_infeasible_weights(self):
        c = (Q("0.12"), Q("0.02")) + (Q(0),) * 6
        result = self.assert_witness(c, Q("0.04"), Q("0.8"))
        self.assertEqual(result["x"], (result["capital"] / 10,) * 8)
        for old, q in (((Q(0),), Q("0.101")), (c, Q("0.80000001")), ((), Q("0.01"))):
            with self.subTest(q=q), self.assertRaisesRegex(rule.Invalid, "INFEASIBLE_STOCK_WEIGHT"):
                rule.minimum(old, 0, q)

    def test_independent_lp(self):
        cases = (
            ((Q(0),) * 8, Q(0), Q("0.8"), rule.ZERO),
            ((Q("0.11"), Q("0.08"), Q("0.02")), Q("0.13"), Q("0.24"), rule.ZERO),
            ((Q("0.06"), Q("0.09")), Q("0.13"), Q("0.07"), rule.ZERO),
            ((Q("0.08"), Q("0.02")), Q(0), Q("0.1"), rule.ZERO),
            ((), Q("0.27"), Q(0), rule.ZERO),
            ((Q(0),) * 8, Q("0.12"), rule.STOCK + rule.TOL / 2, rule.TOL),
        )
        for c, e, q, eps in cases:
            with self.subTest(c=c, q=q):
                analytic = float(self.assert_witness(c, e, q, eps)["minimum"])
                self.assertLessEqual(abs(analytic - rule.independent_lp(c, e, q, eps=eps)), rule.LP_TOL)

    def test_tolerated_saved_weight_is_preserved(self):
        c = (Q(0),) * 8
        q = rule.STOCK + rule.TOL / 2
        a = 1 / (1 + rule.FEE * q)
        order = target(c, Q(0), (q * a / 8,) * 8)
        checked = rule.measure(order, True)
        self.assertEqual(checked["q"], q)
        self.assertEqual(checked["q_excess"], rule.TOL / 2)
        self.assertIsNone(checked["hard_difference"])
        self.assertEqual(checked["excess"], 0)
        self.assertEqual(self.assert_witness(c, Q(0), q, rule.TOL)["minimum"], order["turnover"])

    def test_measurement_distinguishes_sales_and_every_part_of_turnover(self):
        order = target((Q("0.07"), Q("0.06"), Q("0.05")), Q("0.13"), (Q("0.04"), Q(0), Q("0.09")))
        row = rule.measure(order, True)
        self.assertEqual(row["sales"], Q("0.22"))
        self.assertEqual(row["exit"] + row["minimum_net_exit"] + row["excess"], row["turnover"])
        self.assertEqual(row["saving_usd"], row["excess"] * rule.FEE * order["nav"])
        self.assertIsNotNone(row["hard_difference"])
        with self.assertRaisesRegex(rule.Invalid, "SAVED_TURNOVER_OR_FEE"):
            rule.measure({**order, "fee": 0.02}, True)
        with self.assertRaises(rule.Invalid) as result:
            rule.measure({**order, "fee": None}, True)
        self.assertEqual(result.exception.status, run.UNKNOWN)


class Tape:
    DAYS = ("2018-12-31", "2019-01-31", "2019-02-28", "2019-03-29", "2019-04-30")
    END = "2019-05-31"
    BOOKS = ("H",)

    def __init__(self):
        self.trace = []

    def signals(self, root, *, through):
        targets = (
            target((Q(0),), Q(0), (Q("0.08"),)),
            target((Q("0.05"),), Q("0.03"), (Q("0.08"),)),
            target((), Q("0.08"), ()),
            target((Q(0),), Q(0), (Q("0.08"),)),
            target((Q("0.06"),), Q("0.02"), (Q("0.07"),)),
        )
        for day, end, order in zip(self.DAYS, (*self.DAYS[1:], self.END), targets, strict=True):
            self.trace.append(day)
            yield {"job": {"day": day, "end": end, "ready": bool(order["x"]), "keys": ("X",) if order["x"] else ()},
                   "books": {"H": order}}
            if day == through:
                return

    def events(self, *args, **kwargs):
        raise AssertionError("Поток оценок закрыт")


class StudyTests(unittest.TestCase):
    def test_first_lp_controls_and_strict_prefix(self):
        original = rule.minimum
        observed = []
        source = Tape()

        def watched(*args, **kwargs):
            observed.append(tuple(source.trace))
            return original(*args, **kwargs)

        with patch.object(rule, "minimum", side_effect=watched):
            rows, signals, events, lp = run.study(Path("."), source=source, through=source.DAYS[3])
        self.assertEqual(events, [])
        self.assertEqual([r["kind"] for r in signals], ["FIRST_ENTRY", "READY_TO_READY", "TO_CASH", "RETURN"])
        self.assertNotIn(source.DAYS[4], source.trace)
        self.assertEqual(len(observed), 8)
        self.assertEqual([len(x) for x in observed], [1, 1, 2, 2, 3, 3, 4, 4])
        self.assertEqual(lp["calls"], 2)
        self.assertEqual(dict(lp["categories"]), {"ENTRY": 1, "EXIT": 1, "CONTINUING": 1})
        r = run.aggregate(rows)
        self.assertEqual(r["ready_exit"], 0.03)
        self.assertEqual(r["ready_sales"], 0.03)
        self.assertEqual(r["ready_exit_fraction"], 1)

    def test_annual_privacy_pools_isolated_month_with_neighbors(self):
        rows = []
        for end in ("1997-12-31", "1998-06-30", "1998-12-31", "1999-12-31", "2000-12-31"):
            nonzero = end[:4] != "1999"
            rows.append({"end": end, "kind": "READY_TO_READY", "status": "OK",
                         **{key: 0.1 if nonzero else 0.0 for key in run.SUMS}})
        parts = run.annual_partition(rows)
        self.assertEqual(len(parts), 1)
        self.assertEqual(len(parts[0]), 5)
        self.assertTrue(run.broad_enough(parts[0]))


    def test_complementary_sales_subtotal_has_a_privacy_guard(self):
        rows = [
            {"end": "1997-12-31", "kind": "READY_TO_READY", "status": "OK",
             **{key: 0.1 for key in run.SUMS}}
            for _ in range(3)
        ]
        rows.append({"end": "1997-12-31", "kind": "TO_CASH", "status": "OK",
                     **{key: 0.15 for key in run.SUMS}})
        self.assertFalse(run.broad_enough(rows))
        self.assertTrue(run.broad_enough(rows, annual=True))
        self.assertNotIn("ready_exit", run.annual_rollup(rows))


if __name__ == "__main__":
    unittest.main()
