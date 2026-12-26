"""Проверки точных сценариев, декомпозиций и графика R53"""

from collections import defaultdict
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

from research.hq_reviews.r53.results.sol_1.inputs import FIRST, HANDOFF, JAN, LAST, Asset, InputError, exact_row, load
from research.hq_reviews.r53.results.sol_1.risk import calculate, covariance_matrix, tail_weights, variance_records
from research.hq_reviews.r53.results.sol_1.run import write_outputs


def grouped(rows):
    result = defaultdict(list)
    for row in rows:
        result[row["pair"], row["forecast"], row["rounding"]].append(row)
    return result


class ExactTests(unittest.TestCase):
    def test_population_covariance_and_opposite_exposures(self):
        examples = tuple((Fraction(value), Fraction(value)) for value in (-2, -1, 1, 2))
        cov = covariance_matrix(examples)
        self.assertEqual(cov[0, 0], Fraction(5, 2))
        self.assertEqual(cov[0, 1], Fraction(5, 2))
        assets = [Asset(name, name, 100, 100, 100, None, 0) for name in ("X", "Y")]
        summary, atoms, pairs = variance_records({}, assets, (1, -1), cov, Fraction(0))
        self.assertEqual((summary["diagonal_micro2"], summary["cross_micro2"]), (5, -5))
        self.assertEqual([row["contribution_micro2"] for row in atoms], [0, 0])
        self.assertEqual(pairs[0]["cross_term_micro2"], -5)
        self.assertIsNone(pairs[1]["cross_term_micro2"])

    def test_tail_shares_boundary_mass_equally(self):
        results = (-9, -3, -3, -3, 1)
        boundary, below, tied, weights = tail_weights(results)
        self.assertEqual((boundary, below, tied), (-3, 1, 3))
        self.assertEqual(weights, (Fraction(1, 3), Fraction(2, 9), Fraction(2, 9), Fraction(2, 9), 0))
        self.assertEqual(sum(weights), 1)
        self.assertEqual(sum(weight * value for weight, value in zip(weights, results, strict=True)), -5)
        self.assertEqual(tail_weights((1,) * 60)[3], (Fraction(1, 60),) * 60)

    def test_dates_of_rights_and_exact_price_units(self):
        entry_right = Asset("X", "X", 100, 105, 110, FIRST, 100_000)
        january_right = Asset("X", "X", 100, 105, 110, JAN, 100_000)
        last_day_right = Asset("X", "X", 100, 105, 110, LAST, 100_000)
        self.assertEqual((entry_right.return_at(JAN), entry_right.return_at(LAST)), (Fraction(1, 20), Fraction(1, 10)))
        self.assertEqual((january_right.return_at(JAN), january_right.return_at(LAST)), (Fraction(3, 20), Fraction(1, 5)))
        self.assertEqual((last_day_right.return_at(JAN), last_day_right.return_at(LAST)), (Fraction(1, 20), Fraction(1, 5)))

    def test_exact_row_is_binary64(self):
        values = exact_row([0.1, -0.2], 2, ("test",))
        self.assertEqual(values, (Fraction.from_float(0.1), Fraction.from_float(-0.2)))
        self.assertNotEqual(values, (Fraction(1, 10), Fraction(-1, 5)))


class HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets, cls.books, cls.scenarios, cls.forecasts = load(ROOT)
        cls.tables = calculate(cls.assets, cls.books, cls.scenarios, cls.forecasts)

    def test_all_960_outcomes_and_observed_ranks(self):
        specs = self.tables["active.csv"]
        scenarios = grouped(self.tables["scenarios.csv"])
        self.assertEqual((len(specs), len(scenarios), len(self.tables["scenarios.csv"])), (16, 16, 960))
        for row in specs:
            row_key = row["pair"], row["forecast"], row["rounding"]
            left, right = row["pair"].split("-")
            l, r = self.books[left], self.books[right]
            fee = sum(r.fees) - sum(l.fees)
            outcomes = scenarios[row_key]
            results = [v["result_micro"] for v in outcomes]
            for i, vector in enumerate(self.scenarios[row["forecast"], row["rounding"]]):
                manual = fee + sum((a - b) * t for a, b, t in zip(l.exposures, r.exposures, vector, strict=True))
                self.assertEqual((outcomes[i]["scenario_index0"], results[i]), (i, manual))
            mean = sum(results) / 60
            actual = row["actual_micro"]
            lt, eq = sum(result < actual for result in results), results.count(actual)
            self.assertEqual(row["mean_micro"], mean)
            self.assertEqual(row["variance_micro2"], sum(result * result for result in results) / 60 - mean * mean)
            self.assertEqual(row["negative_share"], Fraction(sum(x < 0 for x in results), 60))
            self.assertEqual((row["actual_rank_low"], row["actual_rank_high"]), (lt + 1, lt + eq + 1))
            self.assertEqual(row["last_transition_micro"], actual - row["jan_micro"])
            if row["pair"] == "B-M":
                self.assertEqual((actual, row["jan_micro"], row["last_transition_micro"]),
                                 (701_295_453, -12_824_547, 714_120_000))

    def test_allocations_reconcile_variance_and_tail(self):
        variance_assets = grouped(self.tables["risk_assets.csv"])
        tail_assets = grouped(self.tables["tail_contributions.csv"])
        scenarios = grouped(self.tables["scenarios.csv"])
        variances = {key: values[0] for key, values in grouped(self.tables["variance.csv"]).items()}
        for row in self.tables["tail.csv"]:
            key = row["pair"], row["forecast"], row["rounding"]
            risk = variances[key]
            self.assertEqual(sum(v["diagonal_micro2"] for v in variance_assets[key]), risk["diagonal_micro2"])
            self.assertEqual(sum(v["cross_allocation_micro2"] for v in variance_assets[key]), risk["cross_micro2"])
            self.assertEqual(sum(v["contribution_micro2"] for v in variance_assets[key]), risk["variance_micro2"])
            self.assertEqual(sum(v["tail_weight"] for v in scenarios[key]), 1)
            simple = sorted(v["result_micro"] for v in scenarios[key])[:3]
            self.assertEqual(row["tail_mean_micro"], sum(simple) / 3)
            self.assertEqual(sum(v["tail_micro"] for v in tail_assets[key]), row["tail_mean_micro"])
            self.assertEqual(sum(v["actual_micro"] for v in tail_assets[key]), row["actual_micro"])
            fee = next(v for v in tail_assets[key] if v["component"] == "FEE")
            self.assertEqual((fee["tail_micro"], fee["actual_micro"]), (row["fee_effect_micro"],) * 2)

    def test_rounding_versions_remain_separate(self):
        scenarios = grouped(self.tables["scenarios.csv"])
        once = scenarios["B-M", "HIST", "once"]
        separately = scenarios["B-M", "HIST", "separate"]
        self.assertTrue(any(x["result_micro"] != y["result_micro"] for x, y in zip(once, separately, strict=True)))
        self.assertTrue(all(abs(x["result_micro"] - y["result_micro"]) < Fraction(1, 1_000_000)
                            for x, y in zip(once, separately, strict=True)))

    def test_missing_and_changed_input_fail_closed(self):
        with TemporaryDirectory() as work:
            root = Path(work).resolve()
            with self.assertRaises(InputError) as missing:
                load(root)
            self.assertEqual(missing.exception.status, "UNKNOWN")
            handoff = root / HANDOFF
            handoff.parent.mkdir(parents=True)
            handoff.write_bytes(b"changed")
            with self.assertRaises(InputError) as changed:
                load(root)
            self.assertEqual(changed.exception.status, "STOP")

    def test_artifact_bytes_svg_and_operational_statuses(self):
        output = HERE / "output"
        receipt = json.loads((output / "receipt.json").read_bytes())
        self.assertEqual((receipt["submission"], receipt["S09_M2"], receipt["label_equivalence"]),
                         ("STOP", "STOP", "UNKNOWN"))
        self.assertEqual(receipt["output_rows"], {name: len(rows) for name, rows in self.tables.items()})
        svg = ET.parse(output / "contribution_map.svg").getroot()
        self.assertEqual(svg.attrib["role"], "img")
        self.assertIn("Келли с бустингом", "".join(svg.itertext()))
        with TemporaryDirectory() as tmp:
            result = Path(tmp) / "out"
            write_outputs(result, self.tables, receipt)
            self.assertEqual({p.name for p in result.iterdir()}, {p.name for p in output.iterdir()})
            for path in result.iterdir():
                self.assertEqual(path.read_bytes(), (output / path.name).read_bytes(), path.name)


if __name__ == "__main__":
    unittest.main()
