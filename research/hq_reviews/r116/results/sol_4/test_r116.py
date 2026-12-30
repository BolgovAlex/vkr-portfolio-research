import importlib.util
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))

from api import explain, shared_rules
from audit import MODES, _move, analyze
from run import CYCLE, summarize


def _row(old="", quote="BASIS", signal="2020-01-31", basis_failure="0"):
    return {
        "issue": "1", "date": "2020-02-03", "signal": signal, "old": old,
        "quote": quote, "basis_failure": basis_failure, "cash_failure": "0", "factor": "1",
    }


def _source(**fields):
    return {"issue": "1", "date": "2020-02-03", **fields}


class ExplainTests(unittest.TestCase):
    def test_import_as_standalone_file_and_exact_basis_missing_price(self):
        spec = importlib.util.spec_from_file_location("r116_explain_test", HERE / "api.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        row = _row()
        source = _source(cta="19.0041")
        answer = module.explain([row], source)
        self.assertEqual(answer["main"], Fraction(190041, 10_000))
        self.assertEqual(answer["cta_first"], answer["main"])
        self.assertEqual(answer["provider"], "CTA")
        self.assertEqual(answer["reason"], "CTA_GAP")
        self.assertEqual(answer["old_basis_by_signal"], {"2020-01-31": "UNKNOWN"})
        self.assertIsNone(answer["old_position_value"])
        self.assertIs(answer["execution_allowed"], False)

    def test_existing_path_with_anchor_disagreement_or_cta_dispute(self):
        row = _row("100", "OK")
        baseline = explain([row], _source(anchor="90"))
        self.assertEqual((baseline["main"], baseline["provider"]), (Fraction(100), "PATH"))
        self.assertIs(baseline["aux_disagrees"], True)
        dispute = explain([row], _source(cta="99.99"))
        self.assertIsNone(dispute["main"])
        self.assertEqual(dispute["cta_first"], Fraction(9999, 100))
        self.assertEqual(dispute["reason"], "CTA_VS_PATH")
        self.assertEqual(dispute["provider"], "UNKNOWN")
        self.assertEqual(dispute["cta_first_provider"], "CTA")

    def test_shared_session_uses_cta_or_preserves_two_path_conflict(self):
        rows = [_row("100", "OK", "2019-12-31"), _row("101", "OK")]
        source = _source(cta="100", extra="101")
        originals = deepcopy((rows, source))
        decision = explain(rows, source)
        self.assertEqual((decision["main"], decision["reason"]), (Fraction(100), "CTA_OVERLAP"))
        self.assertEqual((rows, source), originals)
        undecided = explain(rows, _source(extra="101"))
        self.assertEqual(undecided["reason"], "PATH_CONFLICT")
        self.assertIsNone(undecided["main"])
        self.assertIsNone(undecided["cta_first"])

    def test_common_aux_price_and_conflicting_mark_sets(self):
        bar = _row(quote="BAR")
        same = explain([bar], _source(anchor="20", extra="20"))
        self.assertEqual(same["provider"], "ANCHOR+EXTRA")
        self.assertEqual(same["old_basis_by_signal"], {"2020-01-31": "REQUIRES_RECONCILED_HOLDING"})
        self.assertIsNone(same["old_position_value"])
        for source, reason in (
            (_source(cta="20|21", extra="20"), "CTA_CONFLICT"),
            (_source(anchor="20", extra="21"), "AUX_CONFLICT"),
            ({}, "NO_MARK"),
        ):
            with self.subTest(reason=reason):
                result = explain([bar], source)
                self.assertEqual(result["reason"], reason)
                self.assertIsNone(result["main"])
                self.assertIsNone(result["cta_first"])

    def test_bad_keys_times_and_amounts_raise_value_error(self):
        row = _row()
        for rows, source in (
            ([row, row], {}),
            ([row], _source(date="2020-02-04", cta="20")),
            ([row], _source(issue="2", cta="20")),
            ([row], _source(cta="inval")),
            ([row], _source(cta="0")),
            ([_row(signal=row["date"])], {}),
            ([_row() | {"date": "20200203"}], {}),
        ):
            with self.subTest(rows=rows, source=source), self.assertRaises(ValueError):
                explain(rows, source)

    def test_price_directions_use_exact_positive_base(self):
        self.assertEqual(_move("100", "99.99"), ("DECREASED", "-1/100", "-1"))
        self.assertEqual(_move("50", "50.01"), ("INCREASED", "1/100", "2"))
        self.assertEqual(_move("50", ""), ("DISAPPEARED", "UNKNOWN", "UNKNOWN"))
        self.assertEqual(_move("", "50"), ("APPEARED", "UNKNOWN", "UNKNOWN"))
        self.assertEqual(_move("50", "50"), ("UNCHANGED", "0", "0"))
        self.assertEqual(_move("", ""), ("UNCHANGED", "UNKNOWN", "UNKNOWN"))
        self.assertEqual(_move("50.0", "50.00")[0], "UNCHANGED")


class PublishedPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = analyze(ROOT / CYCLE / "shared")
        cls.summary = summarize(ROOT, cls.result)

    def test_coverage_overlay_and_basis_route(self):
        coverage = self.summary["full_coverage"]
        self.assertEqual(
            (coverage["keys"], coverage["rows"], coverage["main_missing"], coverage["cta_first_missing"]),
            (658081, 688850, 1104, 1069),
        )
        self.assertEqual((coverage["new_marks"], coverage["resolved_overlap"]), (299, 13))
        self.assertEqual(coverage["overlay_keys"], 1576)
        repairs = self.result["restored_rows"]
        self.assertEqual(len(repairs), 303)
        self.assertTrue(all(row["old_position_value"] == "UNKNOWN" for row in repairs))
        self.assertTrue(all(row["execution_allowed"] == "false" for row in repairs))
        unit = self.summary["restored_by_initial_quote"]
        self.assertEqual(unit["BASIS"]["path_rows"], 302)
        self.assertEqual(unit["BASIS"]["basis_failure_flagged_here"], 28)
        self.assertEqual(unit["BASIS"]["main_providers"], {"CTA": 8, "EXTRA": 294})
        self.assertEqual(unit["BAR"]["main_providers"], {"CTA": 1})
        self.assertEqual([(row["issue"], row["date"]) for row in repairs if row["old_quote"] == "BAR"],
                         [("85", "2019-12-31")])

    def test_removal_keeps_appearing_lost_and_changed_prices(self):
        effects = self.summary["ablation"]
        cta = effects["NO_CTA"]
        self.assertEqual((cta["conflicts_created"], cta["conflicts_cleared"]), (13, 35))
        self.assertEqual(cta["main"]["price_effects"]["APPEARED"], 35)
        self.assertEqual(cta["main"]["price_effects"]["DISAPPEARED"], 16)
        self.assertEqual(cta["main"]["calendar_dates_with_price_disappearing"], 6)
        self.assertEqual(cta["cta_first"]["price_effects"]["DECREASED"], 32)
        self.assertEqual(cta["cta_first"]["price_effects"]["INCREASED"], 3)
        self.assertEqual(effects["NO_ANCHOR"]["main"]["price_effects"]["UNCHANGED"], 658081)
        self.assertEqual(effects["NO_ANCHOR"]["warning_changed"], 160)
        self.assertEqual(effects["NO_EXTRA"]["main"]["price_effects"]["DISAPPEARED"], 294)
        self.assertEqual(effects["NO_ALL"]["main"]["price_effects"]["DISAPPEARED"], 312)
        self.assertEqual(effects["NO_ALL"]["main"]["missing_after_removal"], 1381)

    def test_redundant_observations_do_not_claim_two_price_repairs(self):
        jointly_lost = self.summary["joint_only_price_losses"]
        self.assertEqual(len(jointly_lost), 2)
        records = self.result["source_effects"]
        for item in jointly_lost:
            identity = (item["issue"], item["date"])
            by_scenario = {row["scenario"]: row for row in records if (row["issue"], row["date"]) == identity}
            self.assertEqual(by_scenario["NO_CTA"]["main_effect"], "UNCHANGED")
            self.assertEqual(by_scenario["NO_CTA"]["main_provider_without"], "EXTRA")
            self.assertEqual(by_scenario["NO_ALL"]["main_effect"], "DISAPPEARED")

    def test_signed_cta_distances_and_diagnostic_one_cent_threshold(self):
        data = self.summary["cta_comparisons"]
        self.assertEqual((data["issue_dates"], data["path_comparisons"]), (48, 95))
        self.assertEqual((data["negative"], data["positive"], data["equal"]), (11, 71, 13))
        self.assertEqual((data["path_comparisons_above_cent"], data["path_comparisons_equal_cent"]), (49, 33))
        for row in self.result["cta_differences"]:
            previous = Fraction(row["old_usd"])
            expected = Fraction(row["cta_usd"]) - previous
            self.assertEqual(Fraction(row["cta_minus_old_usd_exact"]), expected)
            self.assertEqual(Fraction(row["cta_minus_old_bp_exact"]), 10_000 * expected / previous)

    def test_full_decision_conforms_on_published_bar_key(self):
        folder = ROOT / CYCLE / "shared"
        for rows, source, full in shared_rules().sessions(folder):
            if rows[0]["issue"] == "85" and rows[0]["date"] == "2019-12-31":
                decision = explain(rows, source)
                for mode in MODES:
                    self.assertEqual(decision[mode], Fraction(full[mode]))
                self.assertEqual(decision["main"], Fraction(3517, 50))
                self.assertEqual(decision["reason"], "CTA_GAP")
                return
        self.fail("пара BAR отсутствует в выданной панели")


if __name__ == "__main__":
    unittest.main()
