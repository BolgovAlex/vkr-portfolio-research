"""Проверки оборота, денежных порогов и полноты непрерывных границ"""

from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r55.results.sol_1.inputs import EXECUTIONS, FEES, MODELS, SIGNALS, START, load
from research.hq_reviews.r55.results.sol_1.limits import Point, make_points
from research.hq_reviews.r55.results.sol_1.run import calculate, write_outputs
from research.hq_reviews.r55.results.sol_1.turnover import build_packages, pair_value, polynomial_bounds, status


class ExactTests(unittest.TestCase):
    def test_quadratic_certificate_checks_inner_vertex(self):
        bounds = polynomial_bounds((9, -4, 1), Fraction(0), Fraction(5))
        self.assertEqual(bounds, ((5, 2), (14, 5)))
        self.assertEqual(polynomial_bounds((0, 0, 0), Fraction(0), Fraction(1)), ((0, 0), (0, 0)))

    def test_touch_is_admissible_and_zero_slope_has_no_root(self):
        point = Point("2020-01-02", None, None, 800, 1000, 4)
        self.assertEqual(point.root(), 3)
        self.assertEqual(point.share(point.root()), Fraction(4, 5))
        self.assertGreater(point.slack(Fraction(2999, 1000)), 0)
        self.assertLess(point.slack(Fraction(3001, 1000)), 0)
        static = Point("2019-12-31", None, None, 0, 1000, 0)
        self.assertIsNone(static.root())
        self.assertEqual(static.slack(0), static.slack(50))


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dates, cls.days, cls.trades, cls.positions = load(ROOT)
        cls.packages = build_packages(cls.days, cls.trades)
        cls.tables, cls.chart = calculate(ROOT)

    def test_turnover_uses_pretrade_levels_and_signal_norms_separately(self):
        rows = self.tables["turnover.csv"]
        self.assertEqual(len(rows), 18)
        for row in rows:
            model, fee = row["model"], row["fee_bp"]
            f, s = (sum(x.units for x in self.trades[model, date]) for date in EXECUTIONS)
            before = self.days[model, EXECUTIONS[1]].nav + 3 * s + (3 - fee) * f
            signal = self.days[model, SIGNALS[1]].nav + (3 - fee) * f
            self.assertEqual(row["first"], Fraction(10_000 * f, START))
            self.assertEqual(row["second"], Fraction(10_000 * s, before))
            self.assertEqual(row["second_signal"], Fraction(10_000 * s, signal))
            self.assertEqual(row["second_100k"], Fraction(10_000 * s, START))
            self.assertEqual(row["total"] - row["total_100k"], row["second_delta_vs_100k"])
            self.assertEqual(row["total"] - row["total_signal"], row["second_delta_vs_signal"])
            self.assertEqual((row["first_delta_vs_100k"], row["first_delta_vs_signal"]), (0, 0))

    def test_funding_cap_is_closed_and_signal_valuation_has_separate_status(self):
        caps = {"H": Fraction(439970000, 9958051), "B": Fraction(521690000, 9949879),
                "M": Fraction(3833840, 79633)}
        for model in MODELS:
            book = self.packages[model]
            cap = caps[model]
            self.assertEqual(book[1].funding_cap, cap)
            self.assertEqual(status(book, cap), ("FIXED", None))
            self.assertEqual(status(book, cap + Fraction(1, 100_000)), ("PRO_FORMA", SIGNALS[1]))
            self.assertEqual(status(book, 10), ("FIXED", None))
        row = next(r for r in self.tables["limit_points.csv"]
                   if (r["model"], r["fee_bp"], r["date"], r["rule"]) == ("H", 50, "2020-01-31", "80"))
        self.assertEqual((row["status"], row["valuation_status"], row["first_failed_signal"]),
                         ("PRO_FORMA", "FIXED", SIGNALS[1]))

    def test_continuous_derivative_certificate_and_endpoints(self):
        combinations = {("H-M", "GAP"), ("H-M", "RATIO"), ("B-M", "GAP"), ("B-M", "RATIO")}
        proof = {(row["pair"], row["metric"]): row for row in self.tables["turnover_proof.csv"]}
        self.assertEqual(proof.keys(), combinations)
        for (pair, metric), row in proof.items():
            left, right = pair.split("-")
            l, r = self.packages[left], self.packages[right]
            self.assertGreater(row["derivative_num_min"], 0)
            at = row["fee_bp"]
            for fee in (Fraction(0), at, Fraction(50), Fraction(113, 7)):
                a = l[1].before(fee)
                b = r[1].before(fee)
                dp = Fraction(l[1].nominal * l[1].prior_units, a * a)
                dm = Fraction(r[1].nominal * r[1].prior_units, b * b)
                independent = dp - dm if metric == "GAP" else dp * sum(p.turnover(fee) for p in r) - dm * sum(
                    p.turnover(fee) for p in l)
                actual = row["c0"] + fee * row["c1"] + fee ** 2 * row["c2"]
                self.assertEqual(actual, independent * a ** 2 * b ** 2)
        for row in self.tables["turnover_bounds.csv"]:
            l, r = (self.packages[name] for name in row["pair"].split("-"))
            self.assertEqual(row["crossover"], "NONE")
            self.assertEqual(row["min_value"], pair_value(l, r, row["metric"], 0))
            high = row["upper_fee_bp"]
            self.assertEqual(row["max_value"], pair_value(l, r, row["metric"], high))
            self.assertEqual((row["min_at_fee_bp"], row["max_at_fee_bp"]), (0, high))
            self.assertEqual(row["status_at_max"], "FIXED" if row["domain"] == "FUNDED_PREFIX" else "PRO_FORMA")

    def test_nominal_of_full_partial_and_buy_sums_to_second_package(self):
        for model in MODELS:
            for fee in FEES:
                group = [r for r in self.tables["second_package.csv"] if (r["model"], r["fee_bp"]) == (model, fee)]
                package = self.packages[model][1]
                self.assertEqual(sum(r["nominal_micro"] for r in group), package.nominal)
                self.assertEqual(sum(r["turnover_contribution"] for r in group), package.turnover(fee))
                self.assertEqual(sum(r["share_of_packet"] for r in group), 1)
        boosted = {r["action"]: r for r in self.tables["second_package.csv"]
                   if (r["model"], r["fee_bp"]) == ("B", 10)}
        self.assertEqual([boosted[action]["fills"] for action in ("FULL_SALE", "PARTIAL_SALE", "BUY")], [5, 1, 6])
        self.assertEqual(boosted["PARTIAL_SALE"]["nominal_micro"], 383_360_000)

    def test_all_nonlinear_shares_and_exact_fee_thresholds(self):
        methods = {model: make_points(model, self.dates, self.days, self.trades, self.positions) for model in MODELS}
        points = self.tables["limit_points.csv"]
        self.assertEqual(len(points), 1458)
        for row in points:
            point = methods[row["model"]][row["date"], row["security_id"]]
            self.assertEqual(row["share"], Fraction(row["value_micro"], row["nav_micro"]))
            self.assertEqual(row["exceeds"], row["share"] > point.cap)
        thresholds = [row for row in self.tables["limit_thresholds.csv"] if row["domain_outcome"] == "PASS_THEN_BREACH"]
        self.assertEqual(len(thresholds), 13)
        for row in thresholds:
            point = methods[row["model"]][row["date"], row["security_id"]]
            cut = row["fee_bp"]
            self.assertEqual(point.share(cut), point.cap)
            self.assertGreater(point.share((cut + 50) / 2), point.cap)
        summary = {(r["model"], r["fee_bp"]): (r["days_over80"], r["issuer_days_over10"])
                   for r in self.tables["limits.csv"]}
        self.assertEqual([summary["B", fee] for fee in FEES], [(3, 6), (3, 6), (4, 6), (6, 6), (9, 8), (11, 9)])

    def test_growth_uses_unchanged_book_and_decomposes_difference(self):
        rows = self.tables["concentration_growth.csv"]
        self.assertTrue(rows)
        for row in rows:
            delta = row["last_share"] - row["first_share"]
            self.assertGreater(delta, 0)
            self.assertEqual(delta, row["change_at_3"] + row["tariff_difference_in_change"])
            self.assertNotIn(row["date"], EXECUTIONS)

    def test_svg_and_byte_for_byte_repeat_with_stop_and_unknown(self):
        output = HERE / "output"
        receipt = json.loads((output / "receipt.json").read_bytes())
        self.assertEqual((receipt["third_package_scope"], receipt["submission"], receipt["real_execution"]),
                         ("PREPARATION_ONLY", "STOP", "UNKNOWN"))
        self.assertEqual(receipt["output_rows"], {name: len(rows) for name, rows in self.tables.items()})
        node = ET.fromstring(self.chart)
        self.assertEqual(node.attrib["role"], "img")
        self.assertIn("Келли с бустингом", "".join(node.itertext()))
        with TemporaryDirectory() as work:
            dest = Path(work) / "out"
            write_outputs(dest, self.tables, receipt, self.chart)
            self.assertEqual({p.name for p in dest.iterdir()}, {p.name for p in output.iterdir()})
            for path in dest.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
