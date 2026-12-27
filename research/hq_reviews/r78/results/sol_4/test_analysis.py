import unittest
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from evidence import BP, MANIFEST, checked_execution, read_inputs
from run import analyze, encode_fraction
from section import render


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r78").is_dir())


class ArchiveEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables, cls.panels = analyze(REPO)
        cls.by_pair = {(row["year"], row["pair"]): row for row in cls.summary["pairs"]}

    def test_exact_join_and_unconfirmed_orders(self):
        coverage = self.summary["coverage"]
        self.assertEqual([(row["year"], row["batches"], row["archived_fills"], row["unconfirmed_fills"]) for row in coverage],
                         [("2019", 36, 427, 2), ("2020", 36, 442, 23), ("2021", 36, 518, 0)])
        self.assertEqual([row["sessions"] for row in coverage], [252, 253, 252])
        self.assertEqual([row["price_keys"] for row in coverage], [252, 229, 268])
        missing = self.tables["unknown_outcomes.csv"]
        self.assertEqual(len(missing), 25)
        self.assertEqual(sum(row["archived_reference_status"] == "OTHER_BOOK_CONTEXT_ONLY" for row in missing), 2)
        for row in missing:
            self.assertEqual(row["status"], "UNKNOWN")
            self.assertIsNone(row["execution_price_usd"])
            self.assertNotIn("cost_coefficient", row)
        self.assertEqual(self.summary["new_trading"], "STOP")
        self.assertEqual(self.summary["main_fee_10_bp_result"], "UNKNOWN")

    def test_common_key_compensates_exact_quantities(self):
        candidates = [row for row in self.tables["market_keys.csv"]
                      if (row["year"], row["execution"], row["security_id"], row["side"])
                      == ("2020", "2020-10-01", "CUSIP.256677105", "SELL")]
        self.assertEqual(len(candidates), 1)
        row = candidates[0]
        self.assertEqual((row["quantity_B"], row["quantity_M"], row["common_quantity_B_M"]), (56, 56, 56))
        self.assertEqual(row["coefficient_B_minus_M_usd"], 0)
        self.assertEqual(row["cost_coefficient_B_usd"], 56 * Fraction("211.52") * Fraction("0.9997"))
        self.assertEqual([self.by_pair[year, "B-M"]["shared_keys"] for year in ("2019", "2020", "2021")], [56, 76, 84])
        self.assertEqual([self.by_pair[year, "B-M"]["equal_quantity_keys"] for year in ("2019", "2020", "2021")], [1, 9, 0])

    def test_first_roots_use_exact_sign_and_duration(self):
        root_by_year = {"2019": Fraction("43.26333595"), "2020": Fraction("57.48535769"), "2021": Fraction("50.22919960")}
        for year in root_by_year:
            row = self.by_pair[year, "B-M"]
            curve = next(vertex for vertex in self.tables["bounds.csv"] if (vertex["year"], vertex["pair"]) == (year, "B-M"))
            boundary = row["chosen_boundary"]
            self.assertLess(row["first_loss_cap_bp"], row["uniform_max_cap_bp"])
            self.assertEqual(row["first_loss_cap_bp"], -row["initial_difference_usd"] / curve[f"{boundary}_slope_right_usd_per_bp"])
            self.assertLess(abs(row["first_loss_cap_bp"] - root_by_year[year]), Fraction(1, BP * BP))
        for row in self.by_pair.values():
            initial = row["initial_difference_usd"]
            self.assertEqual(row["boundary_status"], "STRICT_CHANGE_POSSIBLE")
            self.assertEqual(row["uniform_status"], "UNREACHABLE")
            self.assertIsNone(row["uniform_first_loss_cap_bp"])
            self.assertGreater(initial * row["uniform_at_max_usd"], 0)
            self.assertEqual(initial - row["touch_cost_x_usd"] + row["touch_cost_y_usd"], 0)
            self.assertLess(initial * row["strict_witness_difference_usd"], 0)

    def test_witnesses_sum_to_exact_reported_costs(self):
        costs = defaultdict(lambda: [Fraction(0), Fraction(0), 0])
        for row in self.tables["witness_shifts.csv"]:
            entry = costs[row["year"], row["pair"], row["case"]]
            self.assertTrue(0 < row["shift_bp"] <= row["headroom_bp"])
            entry[0] += row["cost_x_usd"]
            entry[1] += row["cost_y_usd"]
            entry[2] += 1
        for row in self.tables["witness_summary.csv"]:
            initial = self.by_pair[row["year"], row["pair"]]["initial_difference_usd"]
            self.assertEqual(row["difference_usd"], initial - row["cost_x_usd"] + row["cost_y_usd"])
            if row["case"] != "uniform_endpoint":
                self.assertEqual(costs[row["year"], row["pair"], row["case"]],
                                 [row["cost_x_usd"], row["cost_y_usd"], row["shifted_keys"]])

    def test_piecewise_slopes_and_section_match(self):
        by_curve = defaultdict(list)
        for row in self.tables["bounds.csv"]:
            by_curve[row["year"], row["pair"]].append(row)
        for rows in by_curve.values():
            self.assertEqual(rows[0]["cap_bp"], 0)
            self.assertEqual(rows[-1]["lower_slope_right_usd_per_bp"], 0)
            self.assertEqual(rows[-1]["upper_slope_right_usd_per_bp"], 0)
            for previous, following in zip(rows, rows[1:]):
                step = following["cap_bp"] - previous["cap_bp"]
                self.assertGreater(step, 0)
                for name in ("lower", "upper"):
                    self.assertEqual(following[f"{name}_usd"], previous[f"{name}_usd"] + step * previous[f"{name}_slope_right_usd_per_bp"])
        section = render(self.summary)
        self.assertIn("57,4854", section)
        self.assertIn("4 355,94", section)
        self.assertEqual(len(self.panels), 3)


class AdmissionTests(unittest.TestCase):
    def test_archived_fee_and_direction_are_checked_exactly(self):
        common = {"year": "2019", "model": "H", "signal": "2018-12-31", "execution": "2019-01-02",
                  "security_id": "SYNTHETIC_01", "ordinal": "0", "model_price_usd": "100", "nominal_usd": "200",
                  "headroom_ratio": "1/20", "headroom_bp": "500", "fee_usd": "3/50", "outcome": "FILLED",
                  "fill_record": "PRESENT", "reference_status": "OWN_MODEL_EXECUTION_PRICE", "market_outcome": "UNKNOWN"}
        buy = dict(common, side="BUY", sent="2", filled="2", limit_usd="105")
        sell = dict(common, side="SELL", sent="-2", filled="-2", limit_usd="95")
        self.assertEqual(checked_execution(buy)["cost_coefficient"], Fraction("200.06"))
        self.assertEqual(checked_execution(sell)["cost_coefficient"], Fraction("199.94"))
        with self.assertRaises(ValueError):
            checked_execution(dict(sell, fee_usd="0"))
        with self.assertRaises(ValueError):
            checked_execution(dict(buy, limit_usd="94"))

    def test_unpinned_file_and_non_fraction_serializer_stop(self):
        with TemporaryDirectory() as target:
            path = Path(target) / MANIFEST
            path.parent.mkdir(parents=True)
            path.write_text("wrong\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Изменилась опись"):
                read_inputs(Path(target))
        self.assertEqual(encode_fraction(Fraction(3, 10)), "3/10")
        with self.assertRaises(TypeError):
            encode_fraction({1, 2})


if __name__ == "__main__":
    unittest.main()
