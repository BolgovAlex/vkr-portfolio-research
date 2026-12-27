"""Проверки по неизменным журналам и отдельным математическим тождествам"""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from run import PAIRS, analyze, book_risk, interval, observations, weak_orders
from report import figure, section


class Annual(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = HERE.parents[4]
        cls.summary, cls.paths, cls.orders, cls.triples = analyze(cls.root)
        cls.joint = cls.summary["joint"]

    def test_journal_coverage(self):
        self.assertEqual(self.summary["source_commit"], "b212f4b1cd87c72b07c805b5fd9db9b253133f83")
        self.assertEqual(self.summary["commands_in_source"], 97)
        self.assertEqual(self.summary["new_commands"], 0)
        self.assertEqual(self.summary["risk_json_check"], "MATCH")
        self.assertEqual((len(self.paths), sum(r["sessions"] for r in self.paths)), (9, 1518))
        self.assertEqual(sum(r["blocked_exits"] for r in self.paths), 13)
        self.assertEqual({r["model"] for r in self.paths}, {"B", "H", "M"})

    def test_no_terminal_imputation(self):
        _, matrix, _, _ = observations(self.root)
        self.assertEqual(matrix, dict(B=[None, None, 105196145449],
                                      H=[None, None, 104085779766], M=[None]*3))
        for row in self.paths:
            if row["continuation"] == "STOP":
                self.assertIsNone(row["terminal_micro"])
                self.assertEqual(row["annual_status"], "UNKNOWN")
                self.assertLess(row["sessions"], 252)
                self.assertEqual(row["last_verified"], ["2020-09-01", "2020-08-03",
                                                        "2020-04-01"][int(row["regime"])])
            else:
                self.assertEqual(row["sessions"], 252)
                self.assertEqual(row["last_verified"], "2020-12-30")
                self.assertTrue(row["terminal_micro"] > 0)

    def test_observed_only(self):
        actual = self.summary["observed_B_H"]
        self.assertEqual(actual["diff_micro"], 1110365683)
        self.assertEqual(actual["mass"], "4/9")
        with localcontext() as ctx:
            ctx.prec = 100
            log = (D(105196145449).ln()-D(104085779766).ln())*10000
            self.assertEqual(format(log, ".6f"), actual["log_diff_bp"])
            self.assertEqual(format(log*4/9, ".6f"), actual["observed_part_of_mean_log_bp"])
        self.assertEqual(Q(actual["diff_bp_of_start"]), Q(actual["diff_micro"], 10000000))
        self.assertEqual(Q(actual["observed_part_of_mean_diff_micro"]), Q(1110365683*4, 9))

    def test_thresholds(self):
        for name, book in self.summary["books"].items():
            self.assertEqual(book["verdict"], "UNKNOWN")
            self.assertIsNone(book["point_micro"])
            self.assertEqual(Q(book["completed_mass"])+Q(book["missing_mass"]), 1)
            for threshold in ("0", "10000", "25000"):
                self.assertEqual(book["p_loss_above_usd"][threshold], ["0", "1" if name == "M" else "5/9"])

    def test_order_count_and_observed_constraint(self):
        self.assertEqual(len(weak_orders()), 13)
        self.assertEqual(len(self.orders), 13*13*5)
        self.assertEqual(self.joint["strict_profiles"], 6*6*3)
        self.assertEqual(set(self.joint["allowed_orders"][2]),
                         {"B>M>H", "M>B>H", "B>H>M", "B=M>H", "B>H=M"})
        self.assertEqual(len({(r["order_0"], r["order_1"], r["order_2"]) for r in self.orders}), 845)

    def test_distributions_and_ties(self):
        for row in self.orders:
            for k in PAIRS:
                outcomes = [Q(row[f"{kind}_{k}"]) for kind in ("lag", "win", "tie")]
                self.assertEqual(sum(outcomes), 1)
                self.assertGreaterEqual(min(outcomes), 0)
                if k == "B-H":
                    self.assertGreaterEqual(outcomes[1], Q(4, 9))
        self.assertEqual(sum(r["weak_profiles"] for r in self.triples), 845)
        self.assertEqual(sum(r["strict_profiles"] for r in self.triples), 108)
        self.assertTrue(all(r["strict_profiles"] for r in self.triples))

    def test_independent_indicator_proof(self):
        # Для индикаторов x, y, z в одном режиме допустимы только
        # y+z−1 <= x <= y+z, а в режиме 2 еще и z = 0
        local = [(x, y, z) for x, y, z in product((0, 1), repeat=3) if y+z-1 <= x <= y+z]
        last = [p for p in local if p[2] == 0]
        oracle = {tuple(Q(i+4*j+4*k, 9) for i, j, k in zip(*triple))
                  for triple in product(local, local, last)}
        actual = {tuple(Q(row[k]) for k in PAIRS) for row in self.triples}
        self.assertEqual(actual, oracle)
        self.assertEqual(len(actual), 78)
        self.assertNotIn((0, Q(1, 9), Q(1, 9)), actual)
        self.assertIn((Q(1, 9), Q(1, 9), Q(1, 9)), actual)
        self.assertEqual(len(self.joint["excluded_corners"]), 3)
        self.assertEqual(len(self.joint["elementary_but_unreachable"]), 96-78)

    def test_both_directions(self):
        for k in PAIRS:
            for name, field in [("p_x_lower", "lag"), ("p_y_lower", "win")]:
                observed = {Q(row[f"{field}_{k}"]) for row in self.orders}
                bounds = self.summary["pairs"][k][name]
                self.assertEqual(tuple(map(Q, bounds)), (min(observed), max(observed)))
        self.assertEqual(self.joint["marginal_support"]["B-H"], ["0", "1/9", "4/9", "5/9"])

    def test_majority(self):
        labels = self.joint["majority_relations"]
        self.assertIn("B>H>M>B", labels)
        self.assertIn("H>B>M>H", labels)
        self.assertEqual(len([s for s in labels if s.count(">") == 2]), 6)
        for row in self.orders:
            label = row["strict_mass_majority"]
            if label.startswith("NO_"):
                self.assertTrue(any(max(Q(row["win_"+k]), Q(row["lag_"+k])) <= Q(1, 2)
                                    for k in PAIRS))
                continue
            chain = label.split(">")
            for a, b in zip(chain, chain[1:]):
                field = "win_"+a+"-"+b if a+"-"+b in PAIRS else "lag_"+b+"-"+a
                self.assertGreater(Q(row[field]), Q(1, 2))

    def test_bounds_and_attainment(self):
        for name, lo in [("B", -5196145449), ("H", -4085779766), ("M", None)]:
            row = self.summary["books"][name]
            self.assertEqual(row["var95_micro"], interval(lo, 100000000000))
            self.assertEqual(row["es95_micro"], row["var95_micro"])
        self.assertFalse(self.summary["books"]["M"]["var95_micro"]["minimum_attained"])
        self.assertTrue(self.summary["books"]["B"]["es95_micro"]["maximum_attained"])

    def test_risk_difference_not_risk_of_difference(self):
        for key, floor, ceiling in [("B-H", -105196145449, 104085779766),
                                    ("B-M", -105196145449, None), ("H-M", -104085779766, None)]:
            row = self.summary["pairs"][key]
            self.assertEqual(row["difference_var95_micro"], interval(floor, ceiling))
            self.assertEqual(row["difference_es95_micro"], row["difference_var95_micro"])
            paired_floor = -1110365683 if key == "B-H" else floor
            self.assertEqual(row["paired_loss_var95_micro"], interval(paired_floor, None))
            self.assertEqual(row["paired_loss_es95_micro"], row["paired_loss_var95_micro"])
            self.assertFalse(row["paired_loss_es95_micro"]["maximum_attained"])
            self.assertIsNone(row["point_difference_micro"])
            self.assertIsNone(row["expected_log_diff_bp"])

    def test_demo_cannot_replace_missing(self):
        demo = self.summary["invalid_as_annual_estimate"]
        self.assertEqual(demo["scope"], "ERROR_DEMONSTRATION_ONLY")
        self.assertEqual(demo["difference_var95_es95_micro"], -1110365683)
        self.assertEqual(self.summary["pairs"]["B-H"]["p_x_lower"], ["0", "5/9"])
        self.assertEqual(self.summary["annual_risk_status"], "UNKNOWN")
        with self.assertRaises(ValueError):
            book_risk([1, 2, 3])

    def test_figure_and_text(self):
        svg = ElementTree.fromstring(figure(self.summary, self.triples))
        self.assertEqual(len(svg.findall(".//{*}circle")), 78+1)
        self.assertEqual(len(svg.findall(".//{*}path")), 66+1)
        text = section(self.summary, self.orders)
        for s in ["1 110,365683", "106,112948", "47,161310", "5/9", "UNKNOWN", "figure.svg"]:
            self.assertIn(s, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
