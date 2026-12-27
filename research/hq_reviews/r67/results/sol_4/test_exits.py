import csv
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest import TestCase

from exits import exit_analysis


SECURITY = "SYN.017"
HQ = Path(__file__).resolve().parents[3]
S0, S1, S2 = "2020-01-02", "2020-01-31", "2020-02-28"
D0, D1, D1B, D2 = "2020-01-03", "2020-02-03", "2020-02-04", "2020-03-02"


def quote(signal, day, value, reason=""):
    return {
        "signal": signal, "date": day, "security_id": SECURITY, "source_rows": "1",
        "unit": "USD", "source_status": "conditional_nominal_vendor_close", "source_close_usd": value,
        "admissible_close_usd": value, "share_factor_from_anchor": "1", "cash_failure": "false",
        "basis_failure": "false", "admissible": "UNKNOWN" if reason else "OK", "reason": reason,
    }


def settlement(day, t2, release):
    return {"sale_date": day, "settlement_t_plus_2": t2, "first_open_strictly_after": release}


def fixture(first="100", mid_gap=False, mark_gap=False, reentry=False):
    windows = [
        {"signal": S0, "execution": D0, "end": D0, "sessions": "1"},
        {"signal": S1, "execution": D1, "end": D1B, "sessions": "2"},
        {"signal": S2, "execution": D2, "end": D2, "sessions": "1"},
    ]
    universe = [{"signal": signal, "security_id": SECURITY, "active": active}
                for signal, active in ((S0, "1"), (S1, "0"), (S2, "1" if reentry else "0"))]
    marks = [
        {"signal": signal, "security_id": SECURITY, "mark_usd": value, "nominal_mark_admitted": "0" if missing else "1",
         "admission": "UNKNOWN" if missing else "CONDITIONAL",
         "mark_status": "NO_ANCHOR" if missing else "conditional_nominal_close"}
        for signal, value, missing in ((S1, "104.73", mark_gap), (S2, "100", False))
    ]
    closes = [quote(S0, D0, "100"), quote(S1, D1, first), quote(S1, D1B, "100", "CASH_FAILURE" if mid_gap else ""),
              quote(S2, D2, "100")]
    execution = [closes[0], closes[1], closes[3]]
    settlements = [settlement(D1, "2020-02-05", "2020-02-06"), settlement(D2, "2020-03-04", "2020-03-05")]
    return windows, universe, marks, closes, execution, settlements


class StaticExitTests(TestCase):
    def test_exact_sale_boundary_is_inclusive(self):
        args = fixture()
        original = deepcopy(args)
        result = exit_analysis(*args)
        self.assertEqual(args, original)
        self.assertEqual(result["status"], "OK")
        episode, = result["rows"]["exit_episodes.csv"]
        self.assertEqual((episode["base_first_date"], episode["one_pct_first_date"]), (D1, D2))
        left, right = result["rows"]["exit_regimes.csv"]
        self.assertEqual((left["lower_shift_pct"], left["upper_shift_pct"]), ("0", "1/2"))
        self.assertTrue(left["upper_closed"])
        self.assertFalse(right["lower_closed"])
        self.assertEqual(left["first_open_strictly_after"], "2020-02-06")
        self.assertEqual(right["first_open_strictly_after"], "2020-03-05")
        self.assertEqual(episode["base_price_condition_cap_pct"], "1/2")
        attempt = result["rows"]["exit_attempts.csv"][0]
        self.assertEqual((attempt["max_shift_inclusive_bp"], attempt["first_failing_cent_drop"]), ("50", 51))

    def test_rejected_quote_makes_following_mark_gap_binding(self):
        result = exit_analysis(*fixture(mid_gap=True))
        episode, = result["rows"]["exit_episodes.csv"]
        left, right = result["rows"]["exit_regimes.csv"]
        self.assertEqual(left["first_admitted_exit_date"], D1)
        self.assertEqual((right["status"], right["first_dependency_date"]), ("UNKNOWN", D1B))
        self.assertIsNone(right["first_admitted_exit_date"])
        self.assertEqual(right["later_candidate_after_blocker"], D2)
        self.assertEqual(episode["unknown_dependency_threshold_fraction"], "1/200")
        self.assertFalse(episode["unknown_dependency_inclusive"])
        self.assertTrue(episode["unknown_dependency_in_stress_range"])

    def test_unknown_mark_blocks_earlier_signal(self):
        result = exit_analysis(*fixture(mark_gap=True))
        episode, = result["rows"]["exit_episodes.csv"]
        regime, = result["rows"]["exit_regimes.csv"]
        self.assertEqual((regime["status"], regime["first_dependency_date"]), ("UNKNOWN", S1))
        self.assertIsNone(episode["base_first_date"])
        self.assertEqual(episode["base_later_price_candidate_date"], D2)
        self.assertTrue(episode["unknown_dependency_inclusive"])

    def test_reentry_does_not_create_new_exit_attempt(self):
        result = exit_analysis(*fixture(first="99", reentry=True))
        episode, = result["rows"]["exit_episodes.csv"]
        regime, = result["rows"]["exit_regimes.csv"]
        self.assertEqual((episode["reentry_signal"], episode["attempts"], regime["status"]), (S2, 1, "REENTERED"))
        self.assertIsNone(regime["first_admitted_exit_date"])

    def test_duplicate_quote_is_structural_stop(self):
        windows, universe, marks, closes, execution, settlement_rows = fixture()
        result = exit_analysis(windows, universe, marks, [*closes, closes[0]], execution, settlement_rows)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["reason"], "DUPLICATE_KEY")

    def test_pinned_episodes_and_unknown_pfe_threshold(self):
        base = HQ / "r25"
        paths = (
            "inputs/windows.csv", "inputs/universe.csv", "results/sol_1/output/marks.csv", "results/terra_a/closes.csv",
            "results/terra_a/execution.csv", "results/terra_b/final/settlements.csv",
        )
        sources = []
        for path in paths:
            with (base / path).open(newline="", encoding="utf-8") as file:
                sources.append(list(csv.DictReader(file)))
        result = exit_analysis(*sources)
        self.assertEqual(result["status"], "OK")
        summary = result["summary"]
        self.assertEqual((summary["episodes"], summary["attempts"], summary["reentries"]), (52, 298, 13))
        self.assertEqual((summary["first_pass_base"], summary["first_pass_at_1pct"],
                          summary["first_date_changes_at_1pct"], summary["unknown_dependencies_inside"]), (52, 52, 3, 0))
        episode, = summary["pfe"]
        self.assertEqual((episode["base_first_date"], episode["one_pct_first_date"]), ("2020-07-01", "2020-07-01"))
        self.assertEqual(episode["unknown_dependency_threshold_fraction"], "267/3374")
        self.assertEqual(episode["first_potential_unknown_date"], "2020-11-17")
        self.assertFalse(episode["unknown_dependency_inclusive"])
