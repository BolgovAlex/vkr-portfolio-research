from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from attribution import DataError, START_NAV, exact, read_assets, read_scenarios
from run import INPUTS, calculate, load_pinned, run


ROOT = HERE.parents[4]


class AttributionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load_pinned(ROOT)
        cls.tables = calculate(*cls.inputs)
        cls.accounts = {r["model"]: r for r in cls.tables["account.csv"]}

    def test_account_reconstructs_three_nominal_levels_and_fractional_index(self):
        expected = {
            "H": (78707680000, 23612304, 102699267696, 102139067696),
            "B": (79412540000, 23823762, 102665936238, 102841506238),
            "M": (78764050000, 23629215, 102678760785, 102140210785),
        }
        for book, known in expected.items():
            r = self.accounts[book]
            self.assertEqual(tuple(r[k] for k in ("entry_micro", "fee_micro", "jan_nav_micro",
                                                 "nav_micro")), known)
            self.assertEqual(r["price_micro"] + r["rights_micro"] - r["fee_micro"], r["result_micro"])
            self.assertEqual(r["jan_result_micro"] + r["last_result_micro"], r["result_micro"])
            self.assertEqual(START_NAV + r["result_micro"], r["nav_micro"])
        index = self.accounts["I"]
        self.assertEqual((index["entry_micro"], index["fee_micro"]), (80000000000, 0))
        self.assertIsInstance(index["nav_micro"], Fraction)
        self.assertTrue(103087837423 < index["nav_micro"] < 103087837425)

    def test_rights_cutoff_and_payment_not_counted_twice(self):
        held = {(r["model"], r["symbol"]): r for r in self.tables["account_assets.csv"]}
        self.assertGreater(held["H", "SYY"]["shares"], 0)
        self.assertEqual(held["H", "SYY"]["rights_micro"], 0)
        vz = held["H", "VZ"]
        self.assertEqual((vz["jan_rights_micro"], vz["last_rights_micro"]), (78720000, 0))
        self.assertEqual(self.accounts["H"]["rights_micro"], 171120000)

    def test_three_pairs_change_sign_in_final_session(self):
        pairs = self.tables["pair_realized.csv"]
        self.assertEqual([r["pair"] for r in pairs], ["B-H", "H-M", "B-M"])
        for row, expected in zip(pairs, [(-33331458, 735770000, 702438542),
                                         (20506911, -21650000, -1143089),
                                         (-12824547, 714120000, 701295453)], strict=True):
            self.assertEqual(tuple(row[k] for k in ("jan_result_micro", "last_result_micro",
                                                   "result_micro")), expected)
            self.assertEqual(row["sign_changed"], "YES")
        syy = next(r for r in self.tables["pair_assets.csv"]
                   if (r["pair"], r["symbol"]) == ("B-H", "SYY"))
        self.assertEqual((syy["left_shares"], syy["right_shares"], syy["last_result_micro"]),
                         (0, 95, 518700000))

    def test_pair_projection_matches_direct_mean_of_joint_rows(self):
        _, _, _, hist, ml = self.inputs
        details = self.tables["pair_assets.csv"]
        for forecasts in self.tables["forecast_bridge.csv"]:
            lines = [r for r in details if r["pair"] == forecasts["pair"]]
            for label, src in (("hist", hist), ("ml", ml)):
                cash_rows = [
                    sum(exact(rate) * line["entry_micro"] - line["fee_micro"]
                        for rate, line in zip(row, lines, strict=True))
                    for row in src[forecasts["rounding"]]["rows"]
                ]
                self.assertEqual(sum(cash_rows) / 60, forecasts[f"{label}_micro"])

    def test_forward_reverse_and_errors_before_cancellation(self):
        details = self.tables["forecast_assets.csv"]
        totals = self.tables["forecast_bridge.csv"]
        for row in totals:
            batch = [r for r in details if (r["pair"], r["rounding"]) == (row["pair"], row["rounding"])]
            self.assertEqual(len(batch), 16)
            for x in [row, *batch]:
                self.assertEqual(x["hist_micro"] + x["hist_to_ml_micro"] + x["ml_to_observed_micro"],
                                 x["observed_micro"])
                self.assertEqual(x["ml_micro"] + x["ml_to_hist_micro"] + x["hist_to_observed_micro"],
                                 x["observed_micro"])
            for name in ("hist", "ml"):
                self.assertEqual(row[f"{name}_sum_abs_asset_errors_micro"],
                                 sum(r[f"{name}_abs_error_micro"] for r in batch))
                self.assertGreaterEqual(row[f"{name}_cancelled_abs_error_micro"], 0)
        hm = next(r for r in totals if (r["pair"], r["rounding"]) == ("H-M", "once"))
        self.assertGreater(hm["ml_sum_abs_asset_reduction_micro"], 0)
        self.assertLess(hm["ml_abs_error_reduction_micro"], 0)
        self.assertEqual((hm["assets_better"], hm["assets_worse"], hm["assets_equal"]), (6, 2, 8))

    def test_factor_paths_interaction_and_observed_bridge(self):
        for row in self.tables["factors.csv"]:
            self.assertEqual(row["portfolio_first_micro"] + row["forecast_second_micro"],
                             row["forecast_gap_micro"])
            self.assertEqual(row["forecast_first_micro"] + row["portfolio_second_micro"],
                             row["forecast_gap_micro"])
            self.assertEqual(row["portfolio_second_micro"] - row["portfolio_first_micro"],
                             row["interaction_micro"])
            self.assertEqual(row["forecast_second_micro"] - row["forecast_first_micro"],
                             row["interaction_micro"])
            self.assertEqual(row["portfolio_average_micro"] + row["forecast_average_micro"],
                             row["forecast_gap_micro"])
            self.assertEqual(row["forecast_gap_micro"] + row["b_error_micro"] - row["h_error_micro"],
                             702438542)
            self.assertGreater(row["forecast_average_micro"], row["portfolio_average_micro"])

    def test_rounding_preserves_comparison_but_exact_values_retained(self):
        rows = self.tables["forecast_assets.csv"]
        by_key = {(r["pair"], r["security_id"], r["rounding"]): r for r in rows}
        once_rows = [r for r in rows if r["rounding"] == "once"]
        differences = []
        for r in once_rows:
            other = by_key[r["pair"], r["security_id"], "separate"]
            self.assertEqual(r["ml_abs_error_verdict"], other["ml_abs_error_verdict"])
            differences.append(abs(r["hist_micro"] - other["hist_micro"]))
        self.assertGreater(max(differences), 0)

    def test_scenario_shape_and_order_conflict(self):
        asset_rows, _, forecast, hist, ml = self.inputs
        assets = read_assets(asset_rows)
        altered = dict(forecast, ids=list(reversed(forecast["ids"])))
        with self.assertRaisesRegex(DataError, "Сигнал или порядок сценариев"):
            read_scenarios(assets, altered, {"HIST": hist, "ML": ml})
        broken = dict(hist)
        broken["once"] = {"rows": hist["once"]["rows"][:-1]}
        with self.assertRaisesRegex(DataError, "Матрица сценариев"):
            read_scenarios(assets, forecast, {"HIST": broken, "ML": ml})

    def test_run_repeats_bytes_and_status(self):
        with TemporaryDirectory() as work:
            fresh = Path(work) / "out"
            self.assertEqual(run(ROOT, fresh), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in fresh.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in fresh.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["strict_transition_2020_03_02"],
                              status["training_target_equivalence"], status["annual_risk"]),
                             ("PASS", "STOP", "UNKNOWN", "UNKNOWN"))
            figure = ElementTree.parse(fresh / "forecast_and_result.svg").getroot()
            labels = {"".join(element.itertext()) for element in figure if element.tag.endswith("}text")}
            self.assertTrue({"SYY", "VZ", "+518,70", "+702,44", "141,63", "7,66"} <= labels)

    def test_changed_input_stops_with_artifact(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            changed = root / INPUTS[0]
            changed.parent.mkdir(parents=True)
            changed.write_bytes((ROOT / INPUTS[0]).read_bytes() + b"\n")
            fresh = root / "out"
            self.assertEqual(run(root, fresh), 2)
            self.assertEqual({p.name for p in fresh.iterdir()}, {"status.json", "output.sha256"})
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["actual_credit"]), ("STOP", "UNKNOWN"))
            self.assertIn("Хеш входа не совпал", status["reason"])


if __name__ == "__main__":
    unittest.main()
