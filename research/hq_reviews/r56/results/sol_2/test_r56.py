from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from risk import max_drawdown, polynomial_extrema, sample_variance, variance_update
from run import INPUTS, calculate, load_pinned, run
from valuation import gates_for_books, read_daily, read_tape


ROOT = HERE.parents[4]


class ExitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load_pinned(ROOT)
        cls.tables = calculate(cls.inputs)

    def test_exit_replaces_stock_with_one_net_proceeds_amount(self):
        for row in self.tables["exit.csv"]:
            self.assertEqual(row["exit_micro"], row["cash_micro"] + row["rights_micro"]
                             + row["proceeds_micro"])
            self.assertEqual(row["mark_micro"] - row["cost_micro"], row["exit_micro"])
            self.assertEqual(row["gross_equity_micro"] - row["cost_micro"], row["proceeds_micro"])
            self.assertEqual(row["cost_micro"],
                             row["fee_bp"] * row["gross_equity_micro"] // 10000)
        end = {r["model"]: r for r in self.tables["exit.csv"] if r["fee_bp"] == 10}
        self.assertEqual([end[b]["exit_micro"] for b in "HBM"],
                         [96095139080, 98389449960, 96156989230])
        self.assertEqual([end[b]["rights_micro"] for b in "HBM"], [86300000, 23750000, 82400000])

    def test_double_proceeds_reverses_the_compared_sign(self):
        rows = {r["model"]: r for r in self.tables["accounting_example.csv"]}
        b, m = rows["B"], rows["M"]
        self.assertEqual(b["exit_micro"] - m["exit_micro"], 2232460730)
        self.assertEqual(b["wrong_double_proceeds_micro"] - m["wrong_double_proceeds_micro"],
                         -8913559270)
        self.assertEqual(b["wrong_double_fee_micro"] - m["wrong_double_fee_micro"], 2243606750)

    def test_growth_only_moves_february_and_keeps_signs(self):
        eps = Decimal("0.000000000001")
        for r in self.tables["growth.csv"]:
            self.assertEqual(r["jan_mark_bp"], r["jan_exit_bp"])
            self.assertLessEqual(abs(r["mean_shift_bp"] - r["left_mean_shift_bp"] - r["right_mean_shift_bp"]),
                                 eps)
            self.assertLessEqual(abs(2 * r["mean_shift_bp"] - r["feb_exit_bp"] + r["feb_mark_bp"]),
                                 2 * eps)
            self.assertEqual(r["mean_mark_bp"] > 0, r["mean_exit_bp"] > 0)
            self.assertEqual(r["mark_above_threshold"], r["exit_above_threshold"])
        ref = next(r for r in self.tables["growth.csv"] if (r["pair"], r["fee_bp"]) == ("B-M", 10))
        self.assertEqual(ref["mean_exit_bp"], Decimal("114.757110819747"))

    def test_variance_update_matches_direct_sample_variance(self):
        values = [Fraction(x, 100) for x in (4, -5, 2, 1)]
        amended = [*values[:-1], Fraction(-3, 100)]
        change = variance_update(values[-1], sum(values) / len(values), amended[-1] - values[-1],
                                 len(values))
        self.assertEqual(sample_variance(values) + change, sample_variance(amended))
        for r in self.tables["risk.csv"]:
            self.assertEqual(r["variance_mark"] + r["variance_change"], r["variance_exit"])
            self.assertEqual(r["variance_change"] == 0, r["fee_bp"] == 0)
            self.assertGreaterEqual(r["variance_change"], 0)

    def test_prior_trough_bridge_and_first_date_ties(self):
        toy = [("0", 100), ("1", 110), ("2", 110), ("3", 99), ("4", 99)]
        self.assertEqual(max_drawdown(toy), (Fraction(1, 10), "1", "3"))
        for r in self.tables["risk.csv"]:
            self.assertEqual(r["prior_trough"], "2020-02-27")
            self.assertEqual(r["headroom_to_prior_depth"], 0)
            self.assertGreater(r["mark_excess_over_prior"], 0)
            self.assertEqual(r["headroom_used"] + r["exit_cost_beyond_prior"], r["last_cost_depth"])
            self.assertEqual(r["drawdown_exit"] - r["drawdown_mark"], r["exit_cost_beyond_prior"])

    def test_continuous_proof_checks_vertices_and_all_alternatives(self):
        self.assertEqual(polynomial_extrema((2, -4, 1)), ((-2, 2), (2302, 50)))
        proof = self.tables["risk_proof.csv"]
        self.assertEqual(len(proof), 12)
        for r in proof:
            drawdown = r["metric"] == "MAX_DRAWDOWN"
            self.assertEqual(r["alternatives_checked"], 860 if drawdown else 39)
            self.assertEqual(r["active_end"], "2020-02-28" if drawdown else "2020-02-27")
            self.assertGreater(r["min_numerator"], 0)
        for r in self.tables["risk_curves.csv"]:
            self.assertEqual(r["peak"], "2020-02-14" if r["model"] == "B" else "2020-01-28")
            self.assertEqual(r["trough"], "2020-02-28")

    def test_pair_risk_orders_and_five_point_bound(self):
        for r in self.tables["risk_pairs.csv"]:
            self.assertEqual(r["drawdown_order_mark"], r["drawdown_order_exit"])
            self.assertEqual(r["volatility_order_mark"], r["volatility_order_exit"])
        for r in self.tables["risk_gap_curves.csv"]:
            self.assertEqual(r["within_5pp"], "YES")
            self.assertGreater(r["lower_5pp_guard_min"], 0)
            self.assertGreater(r["upper_5pp_guard_min"], 0)
            self.assertLess(max(abs(r["gap_min"]), abs(r["gap_max"])), Fraction(1, 20))

    def test_funding_thresholds_at_limits_are_inclusive(self):
        paths, _ = read_daily(self.inputs["daily.csv"])
        limits, _ = read_tape(self.inputs["trades.csv"])
        gates, caps = gates_for_books(paths, limits)
        self.assertEqual(caps["H"], Fraction(439970000, 9958051))
        self.assertEqual(caps["M"], Fraction(3833840, 79633))
        self.assertGreater(caps["B"], 50)
        for book in "HBM":
            gate = gates[book]["2020-01-31"]
            self.assertEqual(gate.amounts(caps[book])[-1], 0)
            self.assertLess(gate.amounts(caps[book] + Fraction(1, 10**6))[-1], 0)
        high = [r for r in self.tables["funding_intervals.csv"] if r["fee_to_bp"] == 50]
        self.assertEqual({r["model"]: r["status"] for r in high},
                         {"H": "PRO_FORMA", "B": "FIXED", "M": "PRO_FORMA"})

    def test_run_repeats_bytes_and_scope(self):
        with TemporaryDirectory() as work:
            fresh = Path(work) / "out"
            self.assertEqual(run(ROOT, fresh), 0)
            reference = HERE / "output"
            self.assertEqual(sorted(p.name for p in fresh.iterdir()),
                             sorted(p.name for p in reference.iterdir()))
            for path in fresh.iterdir():
                self.assertEqual(path.read_bytes(), (reference / path.name).read_bytes(), path.name)
            status = json.loads((fresh / "status.json").read_text(encoding="utf-8"))
            self.assertEqual((status["calculation"], status["submission"], status["exit_executability"]),
                             ("PASS", "STOP", "UNKNOWN"))
            picture = ElementTree.parse(fresh / "exit_growth_and_risk.svg").getroot()
            labels = {"".join(e.itertext()) for e in picture if e.tag.endswith("}text")}
            self.assertTrue({"+0,6318", "0,215", "0,270"} <= labels)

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
            self.assertEqual((status["calculation"], status["dependent"], status["submission"]),
                             ("UNKNOWN", "STOP", "STOP"))
            self.assertIn("Хеш входа не совпал", status["reason"])


if __name__ == "__main__":
    unittest.main()
