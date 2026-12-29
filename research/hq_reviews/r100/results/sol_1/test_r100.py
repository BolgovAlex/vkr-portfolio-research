import unittest
from fractions import Fraction as F
from itertools import product
from pathlib import Path

from analysis_r100 import analyze, book_total, monthly_row, turnover_row
from archive import Batch, DISCOUNTS, FEES, START_MICRO, Terminal, read_archive
from turnover_math import LIMIT, Bounds, combine, crossing, monthly_bounds, test_limit


class ExactTurnoverTests(unittest.TestCase):
    def test_exact_initial_base_and_uncertain_month(self):
        fixed = monthly_bounds(12, 100, "OK")
        approx = monthly_bounds(27, 90, "UNKNOWN")
        self.assertEqual(fixed, Bounds(F(3, 25), F(3, 25), F(3, 25)))
        self.assertEqual(approx, Bounds(F(3, 10), F(3, 11), F(1, 3)))
        self.assertEqual(
            combine(iter([fixed, approx])),
            Bounds(F(3, 25) + F(3, 10), F(3, 25) + F(3, 11), F(3, 25) + F(1, 3)),
        )

    def test_pair_bounds_are_reached_by_independent_corners(self):
        left = combine([monthly_bounds(10, 100, "OK"), monthly_bounds(22, 100, "UNKNOWN"),
                        monthly_bounds(32, 80, "UNKNOWN")])
        right = combine([monthly_bounds(30, 100, "OK"), monthly_bounds(15, 50, "UNKNOWN")])
        delta = F(7, 100) - F(1, 25)
        actual = left.difference(right).shifted(delta)
        corners = [
            F(10, 100) + F(22, u * 100) + F(32, v * 80) - F(30, 100) - F(15, w * 50) + delta
            for u, v, w in product((F(9, 10), F(11, 10)), repeat=3)
        ]
        self.assertEqual((actual.low, actual.high), (min(corners), max(corners)))
        self.assertEqual(actual.low, corners[-2])
        self.assertEqual(actual.high, corners[1])

    def test_threshold_equality_and_mixed_bound(self):
        self.assertEqual(test_limit(LIMIT), "PASS")
        self.assertEqual(test_limit(LIMIT + F(1, 10**12)), "FAIL")
        self.assertEqual(Bounds(LIMIT, 0, LIMIT).range_test, "PASS_ALL")
        self.assertEqual(Bounds(LIMIT, LIMIT, 2 * LIMIT).range_test, "MIXED")
        self.assertEqual(Bounds(None, None, LIMIT).range_test, "UNKNOWN")
        self.assertEqual(Bounds(2 * LIMIT, 2 * LIMIT, 3 * LIMIT).range_test, "FAIL_ALL")

    def test_exact_crossing_and_included_interval_endpoints(self):
        interior = crossing(F(61, 400), F(1, 10))
        self.assertEqual((interior.status, interior.b, interior.slope), ("ROOT", 250, F(-1, 100_000)))
        self.assertEqual((interior.pass_from, interior.pass_through), (250, 500))
        at_zero = crossing(F(3, 20), F(1, 10))
        self.assertEqual((at_zero.status, at_zero.b, at_zero.pass_from, at_zero.pass_through), ("ROOT", 0, 0, 500))
        at_end = crossing(F(31, 200), F(1, 10))
        self.assertEqual((at_end.status, at_end.b, at_end.pass_from, at_end.pass_through), ("ROOT", 500, 500, 500))
        increasing = crossing(F(139, 400), F(-1, 10))
        self.assertEqual((increasing.b, increasing.pass_from, increasing.pass_through), (250, 0, 250))

    def test_full_range_constant_and_outside_crossing(self):
        equal = crossing(LIMIT, F(0))
        self.assertEqual((equal.status, equal.pass_from, equal.pass_through), ("ALL", 0, 500))
        fail = crossing(F(26, 100), F(0))
        self.assertEqual((fail.status, fail.b, fail.pass_from), ("NONE", None, None))
        outside = crossing(F(9, 50), F(1, 10))
        self.assertEqual((outside.status, outside.b, outside.affine_root), ("NONE", None, 3000))
        self.assertEqual(crossing(None, F(1, 10)).status, "UNKNOWN")

    def test_blank_monthly_proxy_keeps_known_fixed_start_and_exit(self):
        batch = Batch.from_row(dict(
            year="2021", model="B", month="2", execution="2021-02-01",
            gross_micro="10000", fees_micro="3", nav_after_micro="100", proxy_micro="",
            strict_status="UNKNOWN", recorded="2", missing="0",
        ))
        monthly = monthly_row(batch)
        self.assertIsNone(monthly["base"])
        self.assertIsNone(monthly["base_for_min_micro"])
        self.assertEqual(monthly["fixed_start_base"], F(10_000, START_MICRO))
        exit = Terminal(2021, "B", "2021-12-31", 0, 0, F(100), F(50), F(0), F(50), F(0), F(100))
        result = turnover_row(exit, book_total([monthly]))
        self.assertEqual(result["addition"], F(1, 2))
        self.assertIsNone(result["total"])
        self.assertEqual(result["status"], "UNKNOWN")

    def test_blank_exit_gross_keeps_monthly_sum(self):
        entry = Terminal.from_row(dict(
            year="2021", model="B", date="2021-12-31", b="10", f="0", nav_micro="100",
            cash_micro="40", sales_micro="5", rights_micro="5", stocks_micro="50",
            gross_micro="", fee_micro="0", net_micro="", value_micro="",
        ))
        monthly = monthly_row(Batch(2021, "B", 1, "2021-01-04", F(10), F(100), "OK", 1, 0))
        result = turnover_row(entry, book_total([monthly]))
        self.assertEqual(result["base"], F(1, 10))
        self.assertEqual(result["addition_at_mark"], F(1, 2))
        self.assertIsNone(result["addition"])
        self.assertIsNone(result["total"])


class PublishedArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        cls.books, cls.terminal, cls.hashes = read_archive(root)
        cls.result = analyze(cls.books, cls.terminal)

    def test_shape_coverage_and_no_commission_duplicates(self):
        self.assertEqual({name: len(rows) for name, rows in self.result.items()}, dict(
            monthly=108, turnover=45, limits=45, no_exit=9, roots=27, witnesses=18,
        ))
        self.assertEqual(len(self.terminal), 270)
        keys = {(r["year"], r["model"], r["b"]) for r in self.result["turnover"]}
        self.assertEqual(len(keys), 45)
        self.assertEqual(sum(r["recorded"] for r in self.result["monthly"]), 1387)
        self.assertEqual(sum(r["missing"] for r in self.result["monthly"]), 25)
        self.assertEqual(sum(r["strict_status"] == "UNKNOWN" for r in self.result["monthly"]), 99)
        for key in self.books:
            for b in DISCOUNTS:
                self.assertEqual(len({self.terminal[(*key, b, f)].gross for f in FEES}), 1)

    def test_archive_example_exact_denominator_and_fees(self):
        r = next(r for r in self.result["turnover"] if (r["year"], r["model"], r["b"]) == (2021, "B", 10))
        self.assertEqual(r["exit_gross_micro"], 63_474_791_670)
        self.assertEqual(r["addition"], F(63_474_791_670, 109_630_152_703))
        self.assertEqual(r["addition_at_mark"], F(63_538_330_000, 109_630_152_703))
        self.assertEqual(r["exit_denominator_effect"], r["addition"] - F(63_474_791_670, START_MICRO))
        self.assertEqual(r["total"], r["total_fixed_start"] + r["total_denominator_effect"])
        paid = self.terminal[2021, "B", 10, 3]
        free = self.terminal[2021, "B", 10, 0]
        self.assertEqual(paid.fee, F(19_042_437_501, 1000))
        self.assertEqual(free.value - paid.value, paid.fee)
        higher_fee = self.terminal[2021, "B", 10, 50]
        monthly = [r for r in self.result["monthly"] if (r["year"], r["model"]) == (2021, "B")]
        self.assertEqual(turnover_row(higher_fee, book_total(monthly)), r)

    def test_all_witnesses_attain_all_reported_pair_endpoints(self):
        for row in self.result["limits"]:
            lo, hi = [
                next(
                    r for r in self.result["witnesses"]
                    if (r["year"], r["pair"], r["bound"]) == (row["year"], row["pair"], side)
                ) for side in ("LOW", "HIGH")
            ]
            discount = F(10_000 - row["b"], 10_000)
            for witness, output in ((lo, "low"), (hi, "high")):
                direct = []
                for i, model in enumerate(row["pair"].split("-")):
                    s = witness["left_scale_on_unknown"] if i == 0 else witness["right_scale_on_unknown"]
                    terms = self.books[row["year"], model]
                    total = sum(F(t.gross, t.proxy * (s if t.strict_status == "UNKNOWN" else 1)) for t in terms)
                    source = self.terminal[row["year"], model, 0, 0]
                    direct.append(total + F(source.stocks, source.nav) * discount)
                self.assertEqual(row[output], direct[0] - direct[1])

    def test_exit_changes_only_interval_result_for_B_H_2021(self):
        for row in self.result["limits"]:
            self.assertEqual(row["proxy_test"], row["proxy_test_without_exit"])
            self.assertEqual(row["strict_status"], "UNKNOWN")
            if (row["year"], row["pair"]) == (2021, "B-H"):
                self.assertEqual((row["range_test_without_exit"], row["range_test"]), ("FAIL_ALL", "MIXED"))
                self.assertLessEqual(row["low"], LIMIT)
                self.assertGreater(row["high"], LIMIT)
            else:
                self.assertEqual(row["range_test"], row["range_test_without_exit"])
        self.assertTrue(all(row["status"] == "NONE" and row["b"] is None for row in self.result["roots"]))


if __name__ == "__main__":
    unittest.main()
