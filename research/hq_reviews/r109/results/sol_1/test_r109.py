"""Авторские проверки фаз, сравнимости и фиксированных результатов TEST."""

import csv
import json
import shutil
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

import budget_study
import phase_study
from budget_study import Snapshot, measure_pair
from inputs import read_ledger, read_orders
from limits import Phase, classify, deficit_extrema, guarantee_delta, longest, marked_slacks, measure_phases, phase_counts
from run import LEDGER, MANIFEST, ORDERS, PREVIOUS, run


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]


class PhaseTest(unittest.TestCase):
    def test_touch_empty_and_both_limits(self):
        self.assertEqual(classify(0, 0), "pass")
        self.assertEqual(classify(-1, 0), "only80")
        self.assertEqual(classify(0, -1), "only10")
        self.assertEqual(classify(-1, -2), "both")
        phases = [Phase(100, 0, 0), Phase(100, -1, 0), Phase(100, 0, -1), Phase(100, -2, -3)]
        counts = phase_counts(phases)
        self.assertEqual((counts["breach80"], counts["breach10"], counts["both"], counts["union"]), (2, 2, 1, 3))
        self.assertEqual(marked_slacks(100_000_000, {}), (800_000_000, 100_000_000))
        held = {str(i): 10_000_000 for i in range(8)}
        self.assertEqual(marked_slacks(100_000_000, held), (0, 0))
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            classify(None, 0)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            classify(True, 0)

    def test_rights_to_touch_and_revaluation_with_own_nav(self):
        row = dict(
            nav=100_000, fee=20, slippage=-10, earned=200, revaluation=-55, nav_after=100_135,
            old80=800, old10=200, before_rights80=-1600, before_rights10=-200,
            trade80=0, trade10=0, close80=-55, close10=-1,
        )
        phases = measure_phases(row)
        self.assertEqual(
            [p.nav for p in phases.values()], [100_000, 99_990, 100_190, 100_135],
        )
        self.assertEqual(
            [p.category for p in phases.values()], ["pass", "both", "pass", "both"],
        )
        self.assertEqual(measure_phases(row, previous=True).keys(), {"old", "trade", "close"})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            measure_phases(row | {"trade10": 1})
        with self.assertRaisesRegex(ValueError, "^STOP"):
            measure_phases(row | {"nav_after": 100_190})

    def test_extrema_different_nav_and_longest_ties(self):
        rows = [(0, Phase(100_000_000, -1_000_000, -100)), (1, Phase(20_000_000, -900_000, 0)),
                (3, Phase(10_000, 0, 0)), (4, Phase(20_000_000, -1, 0)), (5, Phase(20_000_000, -1, 0))]
        result = deficit_extrema(rows, "80")
        self.assertEqual((result["longest"], result["start"], result["end"]), (2, 0, 1))
        self.assertEqual((result["usd_step"], result["bps_step"]), (0, 1))
        self.assertEqual((result["max_usd"], result["max_bps"]), (Fraction(1, 10), Fraction(45)))
        self.assertEqual(longest([]), (0, None, None))

    def test_guarantee_only_where_admitted(self):
        phases = {"before_rights": Phase(nav=100, s80=5, s10=4)}
        for gate in ("SALE_FAILED", "NO_GUARANTEE"):
            self.assertIsNone(guarantee_delta(dict(gate=gate, guarantee80=100, guarantee10=100), phases))
        self.assertEqual(guarantee_delta(dict(gate="ADMITTED", guarantee80=5, guarantee10=0), phases), (0, 4))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            guarantee_delta(dict(gate="ADMITTED", guarantee80=6, guarantee10=4), phases)
        with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
            guarantee_delta(dict(gate="ADMITTED", guarantee80=None, guarantee10=4), phases)

    def test_zero_allowed_purchases_remain_distinct_from_unknown_condition(self):
        phases = {name: Phase(100, 15, 20) for name in ("old", "before_rights", "trade", "close")}
        left = dict(model="H", budget="0", step=0, gate="NO_GUARANTEE", guarantee80=None,
                    guarantee10=None, phases=phases)
        right = left | dict(budget="1", gate="ADMITTED", guarantee80=0, guarantee10=0)
        a = Snapshot(100, (), (), (), (), None, (), (), (), 100, ())
        b = Snapshot(100, (), (), (), (), (), (), (), (), 100, ())
        result = measure_pair(left, right, a, b)
        self.assertEqual(result["same_input"], 1)
        self.assertEqual((result["lower_conditional"], result["higher_conditional"], result["conditional_delta"]),
                         (None, 0, None))
        self.assertEqual((result["conditional_diff"], result["sent_diff"], result["end_state_diff"]), (1, 0, 0))


    def test_next_input_releases_claims_without_changing_positions(self):
        a = Snapshot(100, (), (), (), (), (), (), (), (("A", 2, 300),), 70, (("A", 20, 10),))
        b = Snapshot(100, (), (), (), (), (), (), (), (("A", 2, 300),), 90, (("A", 0, 10),))
        self.assertNotEqual(a.final_state, b.final_state)
        self.assertEqual(a.next_input, b.next_input)
        follower = Snapshot(100, (("A", 2),), (("A", 300),), (), (), (), (), (), (), 100, ())
        self.assertEqual(a.next_input, follower.actual_input)


class TapeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ledger = read_ledger(REPO / LEDGER)
        cls.previous = read_ledger(REPO / PREVIOUS, True)
        cls.order_rows = read_orders(REPO / ORDERS, cls.ledger)
        cls.tables, cls.phase = phase_study.analyze(cls.ledger, cls.previous)
        cls.budget_tables, cls.budget = budget_study.analyze(cls.ledger, cls.order_rows)

    def test_all_phases_and_rights_repairs(self):
        self.assertEqual((len(self.ledger), len(self.previous)), (7200, 1800))
        observed = self.phase["by_gate"]
        expected = {"ADMITTED": (4509, 0, 0, 1601), "SALE_FAILED": (947, 318, 277, 420),
                    "NO_GUARANTEE": (1744, 394, 342, 1286)}
        for gate, result in expected.items():
            stages = observed[gate]
            self.assertEqual(
                (stages["old"]["steps"], *(stages[n]["union"] for n in ("before_rights", "trade", "close"))),
                result,
            )
        rights = self.phase["transitions"]["RIGHTS"]
        self.assertEqual((rights["entered_union"], rights["cleared_union"]), (0, 93))
        marks = self.phase["transitions"]["MARK"]
        self.assertEqual((marks["entered_union"], marks["cleared_union"]), (2722, 34))
        self.assertEqual((self.phase["close_to_old_equal"], self.phase["close_to_old_checked"]), (7188, 7188))
        longest_run = self.phase["longest_union"]["close"]
        self.assertEqual((longest_run["model"], longest_run["budget"], longest_run["start"], longest_run["end"]),
                         ("B", "ALL", 237, 284))

    def test_certificates_and_previous_comparison(self):
        result = self.phase["guarantee"]
        self.assertEqual((result["checked"], result["omitted"], result["min80"], result["min10"]),
                         (4509, 2691, 116753576, 6059550))
        rows = [r for r in self.tables["versus_previous"] if r["phase"] == "before_rights"]
        self.assertTrue(all(r["status"] == "UNKNOWN" and r["both"] is None for r in rows))
        close = next(r for r in self.tables["versus_previous"] if r["phase"] == "close"
                     and r["cause"] == "union" and (r["model"], r["budget"]) == ("B", "ALL"))
        self.assertEqual((close["both"], close["new_only"], close["previous_only"]), (375, 78, 58))

    def test_budget_paths_and_matched_inputs(self):
        total, same, own = (self.budget[k] for k in ("all_pairs", "same_inputs", "different_inputs"))
        self.assertEqual((total["steps"], same["steps"], own["steps"]), (5400, 51, 5349))
        self.assertEqual(self.budget["next_inputs_checked"], 7188)
        self.assertEqual((same["fewer_conditional"], same["fewer_sent"], own["fewer_conditional"]), (0, 0, 1623))
        self.assertEqual((same["worse_before_rights_union"], own["worse_before_rights_union"]), (9, 4455))
        self.assertEqual((total["first_sent_diff"], total["first_filled_diff"], total["first_changed_next_step"]),
                         (1, 1, 2))
        entry = self.budget["first_examples"]["same_input_first_sent"]
        self.assertEqual((entry["model"], entry["lower_budget"], entry["higher_budget"], entry["step"]),
                         ("H", "2", "ALL", 1))
        self.assertEqual((entry["lower_filled_buys"], entry["higher_filled_buys"]), (0, 1497))
        own_case = self.budget["first_examples"]["divergences_first_fewer_conditional"]
        self.assertEqual((own_case["step"], own_case["lower_conditional"], own_case["higher_conditional"]),
                         (3, 3239, 2003))

    def test_output_limits_and_missing_orders_retains_phase_result(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in (MANIFEST, LEDGER, PREVIOUS):
                (root / relative.parent).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / relative, root / relative)
            out = root / "output"
            self.assertEqual(run(root, out), 2)
            result = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((result["status"], result["phase_status"]), ("UNKNOWN", "OK"))
            with (out / "limits.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, [
                    "model", "budget", "steps", "admitted", "failed", "unguaranteed", "breach_before_rights",
                    "breach_trade", "breach_close", "breach_admitted_before", "breach_admitted_close",
                ])
                self.assertEqual(len(list(reader)), 12)
            self.assertFalse((out / "budget_pairs.csv").exists())


if __name__ == "__main__":
    unittest.main()
