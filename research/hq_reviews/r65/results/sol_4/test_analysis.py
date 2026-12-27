from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from adapter import analyze
from single import single_stress, uniform_stress


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
HQ = REPO / "research/hq_reviews"
ANALYSIS = HQ / "r65/analysis"
FIXED = HQ / "r63/fixed"
KEY = "2020-01-02/SYNTHETIC.X/buy"


def synthetic_group(b=1, m=0):
    orders = [{"model": model, "fill": shares, "close_cents": 10_000, "limit_cents": 10_010}
              for model, shares in (("B", b), ("M", m)) if shares]
    return {KEY: {"limit_bps": Fraction(10), "close_cents": 10_000,
                  "cost_by_model": {order["model"]: order["fill"] * 10_003 for order in orders}, "orders": orders}}


def check(slack):
    return [{"id": "B/2020-01-02/debit", "model": "B", "signal": "2019-12-31", "phase": "debit",
             "date": "2020-01-02", "slack_micro": slack, "rates": {KEY: Fraction(10_003)}}]


class SingleThresholdTest(unittest.TestCase):
    def test_equal_limit_or_cash_preserves_quantities(self):
        nav = {"B": 1_030_009, "M": 1_000_000, "H": 1_000_000}
        result = single_stress(synthetic_group(), check(30_009), nav)
        pair = result["summary"]["B-M"]
        self.assertEqual((pair["single_status"], pair["single_touch_bp"], pair["single_first_whole_cross_bp"]),
                         ("TOUCH", 3, None))

    def test_one_more_whole_step_with_cash_headroom(self):
        nav = {"B": 1_030_009, "M": 1_000_000, "H": 1_000_000}
        result = single_stress(synthetic_group(), check(50_015), nav)
        pair = result["summary"]["B-M"]
        self.assertEqual((pair["single_status"], pair["single_touch_bp"], pair["single_first_whole_cross_bp"]),
                         ("CROSS", 3, 4))
        whole, = (row for row in result["rows"]["single_witnesses.csv"] if
                  row["pair"] == "B-M" and row["scenario"] == "SINGLE_FIRST_WHOLE_CROSS")
        self.assertEqual((whole["conditional_gap_micro"], whole["adverse_price_move_cents"]), (-10_003, 4))
        self.assertEqual(whole["minimum_cash_slack_micro"], 10_003)

    def test_equal_exposures_on_same_key_cannot_change_gap(self):
        nav = {"B": 1_030_009, "M": 1_000_000, "H": 1_000_000}
        result = single_stress(synthetic_group(1, 1), check(50_015), nav)
        self.assertEqual((result["summary"]["B-M"]["single_status"],
                          result["summary"]["B-M"]["max_single_reduction_micro"]), ("NO", 0))
        common = uniform_stress(synthetic_group(1, 1), check(50_015), nav)
        pair = common["summary"]["pairs"]["B-M"]
        self.assertEqual(pair["same_side_shared_turnover_micro"], 100_000_000)
        self.assertEqual(pair["uniform_net_loss_micro_per_bp"], 0)


class PortfolioIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = analyze(ANALYSIS, FIXED)

    def test_pinned_interface_and_financial_certificates(self):
        result = self.result
        self.assertEqual((result["status"], result["issues"]), ("OK", []))
        self.assertEqual(result["summary"]["inputs"]["filled_orders"], 122)
        self.assertEqual(result["summary"]["inputs"]["execution_groups"], 60)
        self.assertEqual(result["rows"], [
            {"pair": "B-M", "initial_gap_micro": 5_457_851_303, "single_status": "NO", "joint_status": "NO"},
            {"pair": "B-H", "initial_gap_micro": 5_595_269_894, "single_status": "NO", "joint_status": "NO"},
            {"pair": "H-M", "initial_gap_micro": -137_418_591, "single_status": "CROSS", "joint_status": "CROSS"},
        ])
        self.assertEqual(result["summary"]["uniform"]["cap_bp"], "103660646750/3762344043")
        self.assertEqual(result["summary"]["single"]["H-M"]["single_touch_bp"], "57257746250/160461847")
        self.assertEqual(result["summary"]["joint"]["H-M"]["exact_touch_bp"], "1254182310000/14313501161")
        self.assertEqual(result["summary"]["joint"]["B-M"]["max_gain_bound_micro"], 4_315_076_944)
        self.assertEqual(result["summary"]["joint"]["B-H"]["max_gain_bound_micro"], 4_452_445_624)
        json.dumps(result, allow_nan=False)

    def test_each_published_crossing_checked_against_twenty_four_rows(self):
        result = self.result
        tables = result["tables"]
        single = [row for row in tables["single_witness_cash.csv"] if row["scenario"] == "SINGLE_FIRST_WHOLE_CROSS"]
        self.assertEqual(len({row["check"] for row in single}), 24)
        self.assertTrue(all(Fraction(row["remaining_slack_micro"]) >= 0 for row in single))
        for scenario in ("TOUCH", "CROSS", "WHOLE_BP_CROSS"):
            status = [row for row in tables["joint_cash.csv"] if row["scenario"] == scenario]
            self.assertEqual(len(status), 24)
            self.assertTrue(all(row["status"] == "OK" for row in status))

    def test_adapter_loads_by_path_and_missing_panel_remains_unknown(self):
        spec = spec_from_file_location("hq_r65_sol_4", HERE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("missing role adapter")
        imported = module_from_spec(spec)
        spec.loader.exec_module(imported)
        with TemporaryDirectory() as work:
            missing = imported.analyze(Path(work), FIXED)
        self.assertEqual(missing["status"], "UNKNOWN")
        self.assertEqual(missing["issues"], [{"key": "before.csv", "reason": "SOURCE_UNAVAILABLE"}])
        self.assertEqual([row["joint_status"] for row in missing["rows"]], ["UNKNOWN"] * 3)


if __name__ == "__main__":
    unittest.main()
