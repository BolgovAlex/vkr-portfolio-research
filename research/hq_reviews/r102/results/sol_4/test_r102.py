import csv
import json
import tempfile
import unittest
from collections import defaultdict
from pathlib import Path

from audit import audit_future, composition_bounds, monthly_audit, pre_signal, quota
from bridge import validate_bridge
from examples import bridge_examples, link, quote, register
from run import R102, run


class MaskTests(unittest.TestCase):
    def setUp(self):
        self.day = "2021-10-29"
        self.key = "TECH"
        self.calendar = [
            {"signal": self.day, "intervals": "1"},
            {"signal": "2021-11-30", "intervals": ""},
            {"signal": "2021-12-31", "intervals": ""},
        ]
        self.row = {
            "signal": self.day, "series": self.key, "spell": "SPELL",
            "history_close": "253", "history_adj": "253", "history_bars": "252",
            "sources253": "2", "conflict": "0",
        }
        self.after = {
            "signal": self.day, "series": self.key, "next_session": "2021-11-01",
            "month_end": "2021-11-30", "close_next": "1", "close_end": "1",
            "adj_end": "1", "same_source_end": "1", "member_end": "1",
        }

    def test_equal_22_64_253_and_conflict(self):
        for length in (22, 64, 253):
            for delta in (-1, 0):
                size = str(length + delta)
                row = dict(self.row, history_close=size, history_adj=size, history_bars=size)
                _, groups = pre_signal([row], self.calendar)
                masks = groups[self.day][0]["masks"]
                self.assertEqual(masks[f"close{length}"], delta == 0)
                self.assertEqual(masks[f"bars{length}"], delta == 0)
        _, groups = pre_signal([dict(self.row, conflict="1")], self.calendar)
        main, by_mask = monthly_audit("2021-10", self.day, groups[self.day], {})
        self.assertEqual(main["known_conflicts"], 1)
        self.assertEqual(main["p_count"], 0)
        self.assertTrue(all(row["actual_execution_status"] == "UNKNOWN" for row in by_mask))

    def test_missing_current_and_old_history_have_different_counts(self):
        zero = dict(self.row, history_close="0", history_adj="0", history_bars="0")
        days, groups = pre_signal([zero], self.calendar)
        self.assertEqual(days["2021-10"], self.day)
        main, _ = monthly_audit("2021-10", self.day, groups[self.day], {})
        self.assertEqual(main["close_zero_without_conflict"], 1)
        self.assertEqual(main["close_positive_short253_without_conflict"], 0)
        short = dict(zero, history_close="1", history_adj="1")
        _, groups = pre_signal([short], self.calendar)
        main, _ = monthly_audit("2021-10", self.day, groups[self.day], {})
        self.assertEqual(main["close_zero_without_conflict"], 0)
        self.assertEqual(main["close_positive_short253_without_conflict"], 1)

    def test_after_mutation_and_removal_do_not_change_price_masks(self):
        days, groups = pre_signal([self.row], self.calendar)
        cases = ([self.after], [dict(self.after, close_next="0")], [],
                 [dict(self.after, close_next="")])
        observed = []
        masks = []
        for rows in cases:
            outcomes = audit_future(rows, groups, days)
            result, _ = monthly_audit("2021-10", self.day, groups[self.day], outcomes)
            observed.append((result["p_next_yes"], result["p_missing_next"], result["p_next_unknown"]))
            masks.append((result["rows"], result["p_count"], result["bars253"]))
        self.assertEqual(observed, [(1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 0, 1)])
        self.assertEqual(masks, [(1, 1, 0)] * 4)

    def test_duplicate_missing_key_and_wrong_outcome_date(self):
        with self.assertRaisesRegex(ValueError, "повторный ключ"):
            pre_signal([self.row, self.row], self.calendar)
        with self.assertRaisesRegex(ValueError, "заявленным составом"):
            pre_signal([], self.calendar)
        days, groups = pre_signal([self.row], self.calendar)
        with self.assertRaisesRegex(ValueError, "повторный ключ"):
            audit_future([self.after, self.after], groups, days)
        with self.assertRaisesRegex(ValueError, "посторонний ключ"):
            audit_future([dict(self.after, series="OTHER")], groups, days)
        with self.assertRaisesRegex(ValueError, "следующая сессия"):
            audit_future([dict(self.after, next_session=self.day)], groups, days)


class CompositionTests(unittest.TestCase):
    def test_exact_bounds_under_both_nesting_directions(self):
        for large in range(1, 6):
            for small in range(1, large + 1):
                smaller = (1 << small) - 1
                shrink = defaultdict(set)
                expand = defaultdict(set)
                for large_mask in range(1 << large):
                    for small_mask in range(1 << small):
                        sizes = large_mask.bit_count(), small_mask.bit_count()
                        outside = (large_mask & ~smaller).bit_count()
                        shrink[sizes].add(outside)
                        expand[sizes[::-1]].add(-outside)
                for old, new, options in ((large, small, shrink), (small, large, expand)):
                    for (cover_old, cover_new), measures in options.items():
                        result = composition_bounds(old, new, cover_old, cover_new)
                        lo = result["nested_membership_effect_lo"]
                        hi = result["nested_membership_effect_hi"]
                        self.assertEqual(measures, set(range(lo, hi + 1)))
                        res = {cover_old - cover_new - measure for measure in measures}
                        self.assertEqual(min(res), result["nested_residual_lo"])
                        self.assertEqual(max(res), result["nested_residual_hi"])

    def test_december_comparison_without_shared_list_and_quotas(self):
        result = composition_bounds(500, 488, 496, 211)
        self.assertEqual(result["gap_old_minus_new"], 285)
        self.assertEqual((result["nested_membership_effect_lo"], result["nested_membership_effect_hi"]), (8, 12))
        self.assertEqual((result["nested_residual_lo"], result["nested_residual_hi"]), (273, 277))
        self.assertEqual((result["unlinked_coverage_overlap_lo"], result["unlinked_coverage_overlap_hi"]), (0, 211))
        self.assertEqual(result["unlinked_coverage_union_hi"], 707)
        self.assertEqual((quota(488, 90), quota(488, 95)), (440, 464))
        self.assertEqual((quota(500, 90), quota(500, 95)), (450, 475))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.day = "2020-02-17"
        self.cutoff = f"{self.day}T22:00:00Z"
        self.key = ("SYNTHETIC", "ALIAS")
        self.reg = register("ZZ.1", "NOW")
        self.link = link("ALIAS", "ZZ.1")
        self.quote = quote("ALIAS", self.day)

    def resolve(self, records, links, quotes, keys=None):
        return validate_bridge(
            records, links, quotes, [self.key] if keys is None else keys, self.day, self.cutoff
        )

    def test_rename_reentry_reuse_and_proven_absence(self):
        examples = {row["case"]: row for row in bridge_examples()}
        self.assertEqual(examples["before_rename"]["security_id"], examples["renamed_issue"]["security_id"])
        self.assertNotEqual(examples["renamed_issue"]["security_id"], examples["same_symbol_other_issuer"]["security_id"])
        self.assertEqual(examples["first_spell"]["security_id"], examples["second_spell"]["security_id"])
        self.assertEqual(examples["documented_gap"]["status"], "ABSENT_DOCUMENTED")
        self.assertEqual(examples["old_symbol_during_gap"]["status"], "UNKNOWN")
        self.assertEqual(examples["old_symbol_during_gap"]["reason"], "NO_DATED_DOCUMENT")

    def test_different_classes_collision_and_known_ban(self):
        examples = bridge_examples()
        stops = {row["case"]: row["reason"] for row in examples if row["status"] == "STOP"}
        self.assertEqual(stops["wrong_class"], "ISSUER_CLASS_OR_VENUE_MISMATCH")
        self.assertEqual(stops["conflict"], "IDENTIFIER_CONFLICT")
        self.assertEqual(stops["one_quote_two_issues"], "SHARED_QUOTE_DIFFERENT_ISSUES")
        self.assertEqual(stops["quote_wrong_venue"], "QUOTE_VENUE_OR_SCALE_MISMATCH")
        self.assertTrue(all(row["order_status"] == "STOP" for row in examples))

    def test_shared_observation_detected_even_outside_requested_keys(self):
        registrar = [self.reg, register("ZZ.2", "OTHER", class_id="B")]
        links = [self.link, link("OTHER", "ZZ.2", class_id="B")]
        quotes = [self.quote, quote("OTHER", self.day, observation=self.quote["observation_id"])]
        result = self.resolve(registrar, links, quotes)[0]
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["reason"], "SHARED_QUOTE_DIFFERENT_ISSUES")

    def test_future_revision_document_and_quote_strictly_excluded(self):
        before = self.resolve([self.reg], [self.link], [self.quote])
        future_register = dict(self.reg, available_at_utc=self.cutoff, class_id="future", valid_from="INVALID")
        future_link = dict(self.link, available_at_utc=self.cutoff, security_id="future", valid_from="INVALID")
        pending_document = dict(
            self.link, available_at_utc=f"{self.day}T20:00:00Z", evidence_available_at_utc=self.cutoff,
            state="CONFLICT",
        )
        future_quote = dict(self.quote, available_at_utc=self.cutoff, venue="future", session_date="INVALID")
        changed = self.resolve(
            [self.reg, future_register], [self.link, future_link, pending_document], [self.quote, future_quote],
        )
        self.assertEqual(before, changed)
        at_equality = self.resolve([self.reg], [pending_document], [self.quote])[0]
        self.assertEqual(at_equality["link_status"], "UNKNOWN")
        exact_quote = self.resolve([self.reg], [self.link], [future_quote])[0]
        self.assertEqual(exact_quote["link_status"], "OK")
        self.assertEqual(exact_quote["price_status"], "UNKNOWN")

    def test_future_effective_class_does_not_change_past(self):
        new = register("ZZ.1", "FUTURE", start="2020-03-02", interval="b", class_id="B")
        old = dict(self.reg, valid_to="2020-03-02")
        initial = self.resolve([old], [self.link], [self.quote])
        self.assertEqual(self.resolve([old, new], [self.link], [self.quote]), initial)

    def test_link_effective_end_is_exclusive_and_absence_needs_witness(self):
        ended = dict(self.link, valid_to=self.day)
        self.assertEqual(self.resolve([self.reg], [ended], [self.quote])[0]["link_status"], "UNKNOWN")
        claim = dict(self.link, state="NO_ACTIVE_LISTING")
        self.assertEqual(self.resolve([], [claim], [self.quote])[0]["status"], "UNKNOWN")
        proof = dict(claim, evidence_kind="EXCHANGE_TRADING_STATUS")
        result = self.resolve([self.reg], [proof], [self.quote])[0]
        self.assertEqual(result["reason"], "ABSENCE_CONTRADICTS_ACTIVE_REGISTER")
        self.assertEqual(result["status"], "STOP")

    def test_duplicate_empty_document_and_unknown_scale(self):
        with self.assertRaisesRegex(ValueError, "дубликат"):
            self.resolve([self.reg], [self.link, self.link], [self.quote])
        absent = dict(self.link, evidence_id="")
        self.assertEqual(self.resolve([self.reg], [absent], [self.quote])[0]["reason"], "NO_DATED_DOCUMENT")
        no_scale = dict(self.quote, price_basis=None)
        result = self.resolve([self.reg], [self.link], [no_scale])[0]
        self.assertEqual(result["link_status"], "OK")
        self.assertEqual(result["price_status"], "UNKNOWN")
        self.assertEqual(result["actual_execution_status"], "UNKNOWN")
        conflicting_link = dict(self.link, link_id="OTHER")
        self.assertEqual(self.resolve([self.reg], [self.link, conflicting_link], [self.quote])[0]["reason"],
                         "OVERLAPPING_LINKS")


class ReferenceOutputTests(unittest.TestCase):
    def test_public_repeat_and_contract_shapes(self):
        root = next(parent for parent in Path(__file__).resolve().parents if (parent / R102).is_dir())
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "result"
            run(root, out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual([row["archive_signal_months"] for row in summary["windows"]], [300, 311, 311, 311])
            self.assertEqual([row["months_calendar_only"] for row in summary["windows"]], [0, 72, 72, 72])
            self.assertEqual(summary["market_run"], "STOP")
            self.assertEqual(summary["early"]["mask_comparison"]["close253"]["gap_sum"], 9742)
            self.assertEqual(summary["early"]["mask_comparison"]["close253"]["nested_residual_min_sum"], 9356)
            self.assertEqual(summary["early"]["quotas"]["95"]["conditional_gap_p_range"], [208, 253])
            self.assertEqual(summary["observability"]["p"]["close_next_no"], 1)
            self.assertEqual(len(summary["p_next_gap_cases"]), 1)
            self.assertEqual(summary["queue"]["series"], 594)
            with (out / "months.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                self.assertEqual((reader.fieldnames or [])[:11], [
                    "month", "return_month", "rows", "close22", "close64", "close253",
                    "bars22", "bars64", "bars253", "p_count", "p_missing_next",
                ])
                rows = list(reader)
            self.assertEqual(len(rows), 300)
            self.assertEqual(sum(int(row["rows"]) for row in rows), 149328)
            self.assertEqual(rows[-1]["return_month"], "2021-12")
            self.assertFalse(any(row["month"] == "2021-12" for row in rows))
            with (out / "early_comparison.csv").open(newline="", encoding="utf-8") as file:
                comparison = list(csv.DictReader(file))
            self.assertEqual(len(comparison), 222)
            self.assertEqual({row["actual_overlap_status"] for row in comparison}, {"UNKNOWN"})


if __name__ == "__main__":
    unittest.main()
