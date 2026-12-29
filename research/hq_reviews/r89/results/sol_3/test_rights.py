from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

import rights
import run


def synthetic_interval():
    row = {
        "year": "2021", "signal": "2021-08-31", "ordinal": "1", "security_id": "CUSIP.ZZ0000001",
        "entry": "2021-09-01", "exit": "2021-10-01", "sessions_inclusive": "22",
        "status": rights.KNOWN, "price_status": rights.KNOWN, "accrual_status": rights.KNOWN,
        "payment_status": rights.KNOWN, "availability_status": rights.KNOWN,
        "entry_cents": "1000", "exit_cents": "1000",
        "entry_event_rows": "0", "exit_event_rows": "0", "entitled_event_rows": "1",
        "accrued_usd": "59/100", "paid_by_exit_usd": "59/100", "available_at_exit_open_usd": "0",
        "return_accrued_bp": "590", "return_paid_bp": "590", "return_available_bp": "0",
        "price_gaps": "", "event_blockers": "",
    }
    event = {k: row[k] for k in ("year", "signal", "ordinal", "security_id", "entry", "exit")}
    event.update({
        "event_date": "2021-09-15", "kind": "DIVIDEND", "eligibility": "INCLUDED",
        "source_status": rights.KNOWN, "cash_usd": "59/100", "scheduled": "2021-10-01",
        "plan_close": "2021-10-01", "available_open": "2021-10-04",
        "plan_close_status": rights.KNOWN, "available_status": rights.KNOWN,
        "paid_by_exit": "True", "available_by_exit_open": "False",
    })
    return row, event


class ExactArithmeticTests(unittest.TestCase):
    def test_return_and_threshold_use_share_dollars_and_price_cents(self):
        amount = rights.realized_return(1000, 1000, Fraction(59, 100))
        self.assertEqual(amount, Fraction(59, 1000))
        without_right = rights.realized_return(1000, 1001, 0)
        self.assertIsInstance(without_right, Fraction)
        self.assertEqual(without_right, Fraction(1, 1000))
        self.assertIsNone(rights.realized_return(1000, 1001, None))
        self.assertEqual(rights.one_leg_tie(amount, 1000, "I"), Fraction(-59, 100))
        self.assertEqual(rights.one_leg_tie(amount, 1000, "J"), Fraction(59, 100))

    def test_brier_on_tie_averages_binary_losses(self):
        p = Fraction(7, 10)
        self.assertEqual(rights.brier(p, "TIE"), Fraction(29, 100))
        self.assertEqual(rights.correct(p, "TIE"), Fraction(1, 2))
        self.assertEqual(rights.correct(Fraction(1, 2), "J"), Fraction(1, 2))
        self.assertIsNone(rights.brier(p, rights.UNKNOWN))
        self.assertIsNone(rights.correct(p, rights.NO_HORIZON))

    def test_label_swap_leaves_forecast_loss_and_accuracy_intact(self):
        p = Fraction(4, 5)
        for before, after in (("I", "J"), ("J", "I"), ("TIE", "TIE")):
            with self.subTest(winner=before):
                self.assertEqual(rights.brier(p, before), rights.brier(1 - p, after))
                self.assertEqual(rights.correct(p, before), rights.correct(1 - p, after))

    def test_ties_and_missing_outcomes_have_own_labels(self):
        self.assertEqual(rights.transition("I", "TIE"), "I_TO_TIE")
        self.assertEqual(rights.transition("TIE", "J"), "TIE_TO_J")
        self.assertEqual(rights.transition("J", "I"), "J_TO_I")
        self.assertEqual(rights.transition("TIE", "TIE"), "UNCHANGED")
        self.assertEqual(rights.transition(rights.UNKNOWN, "I"), rights.UNKNOWN)
        self.assertEqual(rights.transition(rights.NO_HORIZON, rights.NO_HORIZON), rights.NO_HORIZON)
        self.assertEqual(rights.order(Fraction(1, 10**30)), "I")
        self.assertEqual(rights.order(Fraction(0)), "TIE")

    def test_probability_uses_60_scenarios_with_half_ties(self):
        row = dict(zip(rights.KEY, ("2021", "2021-08-31", "1", "2", "CUSIP.ZZ0000001", "CUSIP.ZZ0000002"),
                       strict=True))
        row.update(h_wins="24", h_ties="3", h_numerator="51")
        self.assertEqual(rights.forecast_probability(row, "h"), Fraction(17, 40))
        with self.assertRaisesRegex(rights.InvalidInput, "INVALID_FORECAST_COUNTS"):
            rights.forecast_probability({**row, "h_numerator": "50"}, "h")


class IntervalChecks(unittest.TestCase):
    def test_event_on_exit_and_payment_on_its_close(self):
        row, event = synthetic_interval()
        event["event_date"] = row["exit"]
        row["exit_event_rows"] = "1"
        leg = rights.parse_leg(row, [event])
        self.assertEqual(leg.returns, {
            "accrued": Fraction(59, 1000), "paid": Fraction(59, 1000),
            "available": Fraction(0), "price_only": Fraction(0),
        })

    def test_event_on_entry_excluded_from_all_four_modes(self):
        row, event = synthetic_interval()
        event.update(event_date=row["entry"], eligibility="EXCLUDED_ENTRY",
                     paid_by_exit="", available_by_exit_open="")
        row.update(entry_event_rows="1", entitled_event_rows="0", accrued_usd="0", paid_by_exit_usd="0",
                   return_accrued_bp="0", return_paid_bp="0")
        self.assertEqual(set(rights.parse_leg(row, [event]).returns.values()), {Fraction(0)})
        with self.assertRaisesRegex(rights.InvalidInput, "WRONG_ENTITLEMENT_BOUNDARY"):
            rights.parse_leg(row, [{**event, "eligibility": "INCLUDED"}])

    def test_exact_exit_open_counts_as_available(self):
        row, event = synthetic_interval()
        event.update(plan_close="2021-09-30", available_open=row["exit"], available_by_exit_open="True")
        row.update(available_at_exit_open_usd="59/100", return_available_bp="590")
        self.assertEqual(rights.parse_leg(row, [event]).returns["available"], Fraction(59, 1000))

    def test_unknown_payment_clock_leaves_amounts_unknown(self):
        row, event = synthetic_interval()
        event.update(plan_close="", available_open="", paid_by_exit="", available_by_exit_open="",
                     plan_close_status=rights.UNKNOWN, available_status=rights.UNKNOWN)
        row.update(payment_status=rights.UNKNOWN, availability_status=rights.UNKNOWN, paid_by_exit_usd="",
                   available_at_exit_open_usd="", return_paid_bp="", return_available_bp="")
        leg = rights.parse_leg(row, [event])
        self.assertEqual(leg.returns["accrued"], Fraction(59, 1000))
        self.assertIsNone(leg.returns["paid"])
        self.assertIsNone(leg.returns["available"])

    def test_missing_event_duplicate_wrong_date_and_unit_fail_closed(self):
        row, event = synthetic_interval()
        invalid = (
            (row, [], "INTERVAL_EVENT_COVERAGE_MISMATCH"),
            (row, [event, deepcopy(event)], "DUPLICATE_INTERVAL_EVENT"),
            (row, [{**event, "paid_by_exit": "False"}], "EVENT_FLAG_DATE_MISMATCH"),
            ({**row, "accrued_usd": "59"}, [event], "EVENT_AMOUNT_MISMATCH_accrued"),
        )
        for interval, events, reason in invalid:
            with self.subTest(reason=reason), self.assertRaisesRegex(rights.InvalidInput, reason):
                rights.parse_leg(interval, events)

    def test_run_writes_stop_for_a_version_conflict(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            request_dir = folder / run.R89
            request_dir.mkdir(parents=True)
            filename = run.R89 / "wrong.csv"
            (folder / filename).write_text("wrong\n", encoding="utf-8")
            (request_dir / "sol_3.sha256").write_text(f"{'0' * 64}  {filename}\n", encoding="utf-8")
            target = folder / "output"
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(ROLE / "run.py"), str(folder), str(target)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "STOP")
            self.assertEqual(report["issues"], [{"key": filename.as_posix(), "reason": "INPUT_HASH_MISMATCH"}])
            self.assertEqual({p.name for p in target.iterdir()}, {"summary.json"})


class PinnedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pairs, cls.legs = run.load(ROOT)
        cls.dates = run.dated(cls.pairs)
        cls.scores = run.aggregate(cls.dates)
        cls.changes, cls.events = run.changed_pairs(cls.pairs)
        cls.overlap = run.overlap(cls.changes, cls.pairs)

    def test_pinned_input_manifest_and_coverage(self):
        versions = run.versions(ROOT)
        self.assertEqual(versions["base_commit"], "ba8a4c46742b74d2368c71a3e1b87d855b869bc3")
        self.assertEqual(len(versions["sha256"]), 10)
        self.assertEqual(len(self.legs), 576)
        self.assertEqual(Counter(p.status for p in self.pairs), {
            rights.KNOWN: 3752, rights.UNKNOWN: 208, rights.NO_HORIZON: 360,
        })
        self.assertEqual(len({p.key[:2] for p in self.pairs}), 36)
        self.assertEqual([p.key for p in self.pairs], sorted({p.key for p in self.pairs}))

    def test_assembly_schema_and_non_imputation(self):
        header = (*rights.KEY, "status", *rights.MODES)
        self.assertEqual(tuple(run.rights_row(self.pairs[0]))[:len(header)], header)
        counts = Counter()
        known_side_preserved = 0
        for pair in self.pairs:
            labels = set(pair.winners.values())
            if pair.status == rights.KNOWN:
                self.assertLessEqual(labels, {"I", "J", "TIE"})
                counts[pair.key[0]] += 1
            else:
                self.assertEqual(labels, {pair.status})
                self.assertEqual(set(pair.margins.values()), {None})
                known_side_preserved += any(leg.returns["accrued"] is not None
                                            for leg in (pair.left, pair.right))
                if pair.status == rights.NO_HORIZON:
                    self.assertEqual((run.rights_row(pair)["entry"], run.rights_row(pair)["exit"]), ("", ""))
        self.assertEqual(counts, {"2019": 1216, "2020": 1290, "2021": 1246})
        self.assertGreater(known_side_preserved, 0)

    def test_strict_reversals_and_ties_for_six_comparisons(self):
        row = {e: next(s for s in self.scores if s["year"] == "ALL" and s["scope"] == "ALL_SIGNALS"
                       and s["weighting"] == "EQUAL_DATE" and (s["before"], s["after"]) == e)
               for e in run.EDGES}
        for e, n in zip(run.EDGES, (58, 77, 88, 25, 44, 19), strict=True):
            with self.subTest(comparison=e):
                self.assertEqual(row[e]["strict_reversals"], n)
                self.assertEqual(row[e]["strict_reversal_share"], Fraction(n, 3752))
                self.assertEqual(row[e]["tie_transitions"], 0)
                self.assertEqual(row[e]["before_only"] + row[e]["after_only"], 0)

    def test_equal_date_brier_and_date_preference_change(self):
        main = {r["after"]: r for r in self.scores if r["year"] == "ALL" and r["scope"] == "ALL_SIGNALS"
                and r["weighting"] == "EQUAL_DATE" and r["before"] == "accrued"}
        self.assertEqual(run._display(main["paid"]["brier_b_minus_h_before"]), "0.002682500370")
        for mode, expected in (("paid", "0.003094449532"), ("available", "0.003123355811"),
                               ("price_only", "0.003145000833")):
            self.assertEqual(run._display(main[mode]["brier_b_minus_h_after"]), expected)
        switch = next(r for r in self.dates if r["signal"] == "2019-04-30"
                      and (r["before"], r["after"]) == ("accrued", "paid"))
        scores = run._dated_output(switch)
        self.assertEqual((scores["favored_before"], scores["favored_after"], scores["n_common"]), ("B", "H", 105))
        self.assertLess(scores["brier_b_minus_h_before"], 0)
        self.assertGreater(scores["brier_b_minus_h_after"], 0)

    def test_alternative_weightings_and_august_exclusion(self):
        rows = [r for r in self.scores if r["year"] == "ALL"
                and (r["before"], r["after"]) == ("accrued", "price_only")]
        indexed = {(r["scope"], r["weighting"]): r for r in rows}
        complete = indexed["ALL_SIGNALS", "FULL_DATES"]
        full = indexed["ALL_SIGNALS", "EQUAL_DATE"]
        pairs = indexed["ALL_SIGNALS", "EQUAL_PAIR"]
        without = indexed["WITHOUT_2021_08_31", "EQUAL_DATE"]
        self.assertEqual((complete["used_dates"], complete["used_pairs"]), (21, 2520))
        self.assertEqual((without["used_dates"], without["used_pairs"]), (32, 3632))
        self.assertNotEqual(pairs["brier_b_minus_h_after"], full["brier_b_minus_h_after"])
        self.assertLess(complete["brier_gap_change"], 0)
        self.assertGreater(full["brier_gap_change"], 0)
        self.assertTrue(all(r["favored_after"] == "H" for r in rows))

    def test_overlap_partitions_common_pairs(self):
        a = next(r for r in self.overlap if r["year"] == "ALL"
                 and (r["variant_a"], r["variant_b"]) == ("paid", "available"))
        self.assertEqual(tuple(a[k] for k in ("n_comparable_all_three", "both_changed", "only_a_changed",
                                              "only_b_changed", "either_changed")), (3752, 55, 3, 22, 80))

    def test_dated_payout_crosses_exact_threshold_on_the_second_share(self):
        pair = next(p for p in self.pairs if p.key ==
                    ("2019", "2019-01-31", 3, 14, "CUSIP.233331107", "CUSIP.92939U106"))
        side, leg, event, removed, _ = next(rights.removed_events(pair, "paid", "available"))
        self.assertEqual((side, leg.entry_cents, removed), ("J", 7281, Fraction(-59, 100)))
        self.assertEqual((event["event_date"], event["plan_close"], event["available_open"]),
                         ("2019-02-13", "2019-03-01", "2019-03-04"))
        self.assertEqual((pair.winners["paid"], pair.winners["available"]), ("J", "I"))
        gap = pair.margins["available"]
        tie = rights.one_leg_tie(gap, leg.entry_cents, side)
        self.assertEqual(tie, Fraction(14149, 65200))
        epsilon = Fraction(1, 10**6)
        for delta, winner in ((tie - epsilon, "I"), (tie, "TIE"), (tie + epsilon, "J")):
            self.assertEqual(rights.order(gap - delta * 100 / leg.entry_cents), winner)
        self.assertEqual(run._difference(pair.scoring("paid")), Fraction(-19, 240))
        self.assertEqual(run._difference(pair.scoring("available")), Fraction(7, 80))

    def test_events_reconcile_each_exact_margin_shift(self):
        changes_by_pair = defaultdict(Fraction)
        def key(row):
            return tuple(row[name] for name in (*rights.KEY, "before", "after"))
        for event in self.events:
            changes_by_pair[key(event)] += Fraction(event["gap_change_exact"])
        self.assertEqual((len(self.changes), len(self.events), len(changes_by_pair)), (311, 325, 311))
        for row in self.changes:
            self.assertEqual(changes_by_pair[key(row)], Fraction(row["gap_after_exact"])
                             - Fraction(row["gap_before_exact"]))

    def test_entry_exit_boundary_counts_and_same_event_on_two_intervals(self):
        rows = run.boundary_rows(self.legs)
        self.assertEqual(Counter(r["boundary"] for r in rows), {
            "RIGHT_ON_ENTRY": 3, "RIGHT_ON_EXIT": 3, "PAY_AT_EXIT_CLOSE": 24, "AVAILABLE_AT_EXIT_OPEN": 17,
        })
        examples = {r["boundary"]: r["credited_accrued_usd"] for r in rows
                    if r["security_id"] == "CUSIP.723484101" and r["event_date"] == "2019-11-01"}
        self.assertEqual(examples, {"RIGHT_ON_EXIT": Fraction(313, 400), "RIGHT_ON_ENTRY": Fraction(0)})

    def test_run_writes_complete_result_in_a_new_directory(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "output"
            run.run(ROOT, target)
            with (target / "rights.csv").open(encoding="utf-8") as file:
                self.assertEqual(sum(1 for _ in file), 4321)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "OK")
            self.assertEqual(report["actual_cash_availability"], rights.UNKNOWN)
            self.assertEqual(report["full_dates_accrued_to_price_only"]["used_dates"], 21)
            chapter = (target / "section.md").read_text(encoding="utf-8")
            self.assertIn("14149/65200", chapter)
            self.assertIn("3 752 сравнимы", chapter)
            self.assertEqual(len(list(target.iterdir())), 12)

    def test_unscored_horizon_and_stop_probes_are_preserved(self):
        foregone = [r for r in self.dates if r["status"] == rights.NO_HORIZON]
        self.assertEqual(len(foregone), 18)
        self.assertTrue(all(r["n_common"] == 0 and r["score_vector"] == (None,) * 8 for r in foregone))
        status = {r["case"]: r["status"] for r in run.diagnostics()}
        self.assertEqual(status["FORECAST_COUNT_CONFLICT"], "STOP")
        self.assertEqual(status["UNKNOWN_PRESERVED"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
