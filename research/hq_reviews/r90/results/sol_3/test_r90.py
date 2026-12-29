from collections import Counter, defaultdict
from dataclasses import replace
from fractions import Fraction as F
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from compatibility import solve
from rights import KNOWN, STOP, UNKNOWN, Refusal, apply_quantity, assemble, book_rights, parse_event, price_move
import run


class ExactSystemTests(unittest.TestCase):
    def test_exact_ranks_and_unique_solution(self):
        ans = solve(((15,), (30,), (17,)), (F(75, 4), F(75, 2), F(85, 4)), 1)
        self.assertEqual((ans.rank, ans.augmented_rank), (1, 1))
        self.assertEqual(ans.vertices, ((F(5, 4),),))
        self.assertEqual(ans.bounds(0), (F(5, 4), F(5, 4), "FIXED"))
        self.assertEqual((ans.independent_checks, ans.checked_rows), (2, (0, 1, 2)))

    def test_extra_row_detects_one_cent_mismatch(self):
        ans = solve(((15,), (30,), (17,)), (F(75, 4), F(75, 2), F(85, 4) + F(1, 100)), 1)
        self.assertEqual((ans.rank, ans.augmented_rank), (1, 2))
        self.assertFalse(ans.linear_compatible)
        self.assertFalse(ans.nonnegative_compatible)
        self.assertEqual(ans.bounds(0), (None, None, "EMPTY"))

    def test_consistent_equalities_can_exclude_nonnegative_rights(self):
        ans = solve(((2,), (3,)), (-2, -3), 1)
        self.assertEqual((ans.rank, ans.augmented_rank), (1, 1))
        self.assertEqual(ans.linear_fixed, (F(-1),))
        self.assertTrue(ans.linear_compatible)
        self.assertFalse(ans.nonnegative_compatible)

    def test_underdetermined_equalities_can_give_unique_nonnegative_solution(self):
        ans = solve(((2, 1),), (0,), 2)
        self.assertEqual(ans.rank, 1)
        self.assertEqual(ans.linear_fixed, (None, None))
        self.assertEqual(ans.vertices, ((F(0), F(0)),))
        self.assertEqual(ans.bounds(1), (F(0), F(0), "FIXED"))

    def test_bounded_segment_and_independent_unbounded_column(self):
        ans = solve(((2, 1, 0), (4, 2, 0)), (3, 6), 3)
        self.assertEqual(ans.vertices, ((F(0), F(3), F(0)), (F(3, 2), F(0), F(0))))
        self.assertEqual(ans.bounds(0), (F(0), F(3, 2), "INTERVAL"))
        self.assertEqual(ans.bounds(1), (F(0), F(3), "INTERVAL"))
        self.assertEqual(ans.bounds(2), (F(0), None, "UNBOUNDED"))
        self.assertEqual(ans.zero_columns, (2,))

    def test_zero_matrix_is_free_only_with_zero_rhs(self):
        ans = solve(((0,), (0,), (0,)), (0, 0, 0), 1)
        self.assertEqual((ans.rank, ans.augmented_rank, ans.bounds(0)), (0, 0, (F(0), None, "UNBOUNDED")))
        wrong = solve(((0,), (0,), (0,)), (0, 0, F(1, 100)), 1)
        self.assertEqual((wrong.rank, wrong.augmented_rank), (0, 1))
        self.assertFalse(wrong.linear_compatible)
        self.assertTrue(solve(((), (), ()), (0, 0, 0), 0).nonnegative_compatible)

    def test_one_book_only_column_and_shift_into_its_span(self):
        ans = solve(((0,), (116,), (0,)), (0, F(2639, 25), 0), 1)
        self.assertEqual(ans.checked_rows, (0, 2))
        shifted = solve(((0,), (116,), (0,)), (0, F(2639, 25) + F(1, 100), 0), 1)
        self.assertTrue(shifted.nonnegative_compatible)
        self.assertNotEqual(ans.vertices, shifted.vertices)

    def test_negative_coefficients_and_nonrectangular_inputs_rejected(self):
        for coeffs, rhs, width in ((((-1,),), (0,), 1), (((1,), (2,)), (1,), 1), (((1, 2),), (1,), 1)):
            with self.subTest(coeffs=coeffs, rhs=rhs), self.assertRaisesRegex(ValueError, "INVALID_QUANTITY_MATRIX"):
                solve(coeffs, rhs, width)


class BoundariesTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "year": "2021", "signal": "2021-08-31", "ordinal": "1", "security_id": "CUSIP.ZZ0000001",
            "entry": "2021-09-01", "exit": "2021-10-01", "event_date": "2021-09-10", "kind": "dividends",
            "event_class": "POSITIVE_RATE", "eligibility": "INCLUDED", "source_status": KNOWN,
            "cash_usd": "1/2", "scheduled": "2021-10-01",
            "plan_close": "2021-10-01", "plan_close_status": KNOWN, "paid_by_exit": "True",
            "available_open": "2021-10-04", "available_status": KNOWN, "available_by_exit_open": "False",
        }

    def event(self, **fields):
        row = {**self.row, **fields}
        return parse_event(row, row["entry"], row["exit"])

    def test_entry_excluded_exit_included_no_double_cash(self):
        exit_event = self.event(event_date="2021-10-01")
        self.assertEqual(exit_event.amounts, (F(1, 2), F(1, 2), F(0)))
        entry_event = self.event(event_date="2021-09-01", eligibility="EXCLUDED_ENTRY",
                                 paid_by_exit="", available_by_exit_open="")
        self.assertEqual(tuple(apply_quantity(13, x) for x in entry_event.amounts), (0, 0, 0))

    def test_exact_exit_open_is_available_in_same_period(self):
        ev = self.event(plan_close="2021-09-30", available_open="2021-10-01", available_by_exit_open="True")
        self.assertEqual(ev.amounts, (F(1, 2), F(1, 2), F(1, 2)))

    def test_payment_flag_and_right_outside_window_rejected(self):
        with self.assertRaisesRegex(Refusal, "PAYMENT_FLAG_MISMATCH"):
            self.event(available_by_exit_open="True")
        with self.assertRaisesRegex(Refusal, "EVENT_WINDOW_MISMATCH"):
            self.event(event_date="2021-10-04")

    def test_proven_zero_is_different_from_unknown_positive_position(self):
        self.assertEqual(apply_quantity(0, None), F(0))
        self.assertIsNone(apply_quantity(5, None))
        self.assertEqual(apply_quantity(5, F(3, 50)), F(3, 10))


class PinnedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.periods = run.load(ROOT)
        cls.rights, cls.pairs, cls.events = run.right_rows(cls.periods)
        cls.account_summary, cls.pair_summary = run.right_summaries(cls.rights, cls.pairs)
        cls.equations, cls.checks, cls.rates, cls.vertices = [], [], [], []
        for period in cls.periods:
            related = {r["model"]: r for r in cls.rights if tuple(r[k] for k in run.PERIOD) == period.key}
            for dst, batch in zip((cls.equations, cls.checks, cls.rates, cls.vertices),
                                  run.diagnose_period(period, related), strict=True):
                dst.extend(batch)

    def test_pinned_input_manifest_and_assembly_order(self):
        self.assertEqual(len(run.version_inputs(ROOT)["sha256"]), 11)
        self.assertEqual(len(self.periods), 33)
        self.assertEqual([a["model"] for a in self.rights[:3]], ["H", "B", "M"])
        self.assertEqual([a["pair"] for a in self.pairs[:3]], ["B-H", "H-M", "B-M"])
        self.assertEqual(len(self.rights), 99)
        self.assertEqual(len(self.pairs), 99)
        self.assertEqual(tuple(self.rights[0])[:11], (*run.PERIOD, "model", "accrued_usd", "paid_usd",
                                                    "available_usd", "known_accrued_usd", "unknown_held"))

    def test_missing_position_cannot_turn_into_proven_zero(self):
        inputs = [run._read(ROOT, p) for p in run.INPUTS]
        accounts, positions, outside, intervals, events = inputs
        missing_zero = [r for r in positions if not (r["year"] == "2019" and r["period"] == "3"
                                                    and r["security_id"] == "CUSIP.233331107")]
        self.assertEqual(len(missing_zero), 527)
        self.assertFalse(any(int(r[f"q_{m}"]) for m in run.BOOKS for r in positions
                             if r["year"] == "2019" and r["period"] == "3" and r["security_id"] == "CUSIP.233331107"))
        with self.assertRaisesRegex(Refusal, "EVENT_WITHOUT_ACTIVE_WINDOW|R80_ACTIVE_ROSTER_MISMATCH"):
            assemble(accounts, missing_zero, outside, intervals, events)

    def test_lost_event_and_duplicate_stop_on_real_projection_copy(self):
        accounts, positions, outside, intervals, events = (run._read(ROOT, p) for p in run.INPUTS)
        with self.assertRaisesRegex(Refusal, "R80_EVENT_COVERAGE_MISMATCH"):
            assemble(accounts, positions, outside, intervals, events[1:])
        with self.assertRaisesRegex(Refusal, "DUPLICATE_KEY"):
            assemble(accounts, positions, outside, intervals, [*events, events[0]])

    def test_exact_coverage_for_known_and_unknown_state_totals(self):
        self.assertEqual(sum(r["all_phases_known"] for r in self.rights), 75)
        self.assertEqual(sum(r["unknown_held"] for r in self.rights), 28)
        self.assertEqual(sum(r["unknown_accruals_with_zero_quantity"] for r in self.rights), 14)
        common = Counter(r["year"] for r in self.pairs if r["pair"] == "B-H" and r["all_three_books_all_phases"])
        self.assertEqual(common, {2019: 6, 2020: 9, 2021: 7})
        first = run._find(self.rights, 2019, 2, model="B")
        self.assertEqual(first["known_accrued_usd"], F(33507, 200))
        self.assertEqual(first["unknown_held"], 1)
        self.assertTrue(all(first[f"{m}_usd"] is None for m in run.PHASES))

    def test_position_without_endpoint_preserves_known_rights(self):
        period = next(p for p in self.periods if p.key[:2] == (2021, 1))
        pos = next(p for p in period.positions if p.security_id == "CUSIP.370334104")
        lost = replace(pos, entry_cents=None, price_status=UNKNOWN)
        changed = replace(period, positions=tuple(lost if p == pos else p for p in period.positions))
        for i in range(3):
            self.assertEqual(book_rights(changed, i), book_rights(period, i))
            self.assertIsNone(price_move(changed, i))
        rights, _, _ = run.right_rows((changed,))
        _, checks, _, _ = run.diagnose_period(changed, {r["model"]: r for r in rights})
        self.assertEqual(checks[0]["status"], UNKNOWN)
        self.assertIn("MISSING_PRICE_ENDPOINT:B", checks[0]["reason"])

    def test_position_event_totals_reconcile_phase_by_phase(self):
        event_book = defaultdict(list)
        for e in self.events:
            event_book[tuple(e[k] for k in (*run.PERIOD, "model"))].append(e)
        for row in self.rights:
            events = event_book[tuple(row[k] for k in (*run.PERIOD, "model"))]
            for phase in run.PHASES:
                name = f"{phase}_usd"
                parts = [e[name] for e in events]
                expected = None if None in parts else sum(parts, F(0))
                self.assertEqual(expected, row[name])
            self.assertEqual(row["known_accrued_usd"], sum(e["accrued_usd"] for e in events
                                                           if e["accrued_usd"] is not None))

    def test_dated_payout_changes_pair_rights_contribution(self):
        e = next(row for row in self.events if (row["year"], row["period"], row["model"], row["security_id"]) ==
                 (2021, 1, "B", "CUSIP.370334104"))
        self.assertEqual((e["quantity"], e["rate_usd_per_share"], e["plan_close"], e["available_open"]),
                         (170, F(51, 100), "2021-02-01", "2021-02-02"))
        self.assertEqual((e["accrued_usd"], e["paid_usd"], e["available_usd"]), (F(867, 10), F(867, 10), F(0)))
        a = run._find(self.rights, 2021, 1, model="B")
        b = run._find(self.rights, 2021, 1, model="H")
        pair = run._find(self.pairs, 2021, 1, pair="B-H")
        self.assertEqual(pair["accrued_bp"], 10000 * (F(6887, 50) / a["nav_start_usd"]
                                                     - F(1956, 25) / b["nav_start_usd"]))
        self.assertEqual(pair["available_bp"], -10000 * F(162, 5) / b["nav_start_usd"])
        self.assertGreater(pair["paid_bp"], 0)

    def test_common_pair_cohorts_and_averaging(self):
        def row(pair, group):
            return next(r for r in self.pair_summary if r["year"] == "ALL" and (r["pair"], r["cohort"]) == (pair, group))
        bh = row("B-H", "all_three_books_all_phases")
        self.assertEqual(bh["common_periods"], 22)
        known = [r for r in self.pairs if r["pair"] == "B-H" and r["all_three_books_all_phases"]]
        self.assertEqual(bh["mean_accrued_bp"], sum(r["accrued_bp"] for r in known) / 22)
        self.assertLess(bh["mean_accrued_bp"], 0)
        self.assertGreater(bh["mean_available_bp"], 0)
        self.assertEqual(row("H-M", "both_books_all_phases")["common_periods"], 26)

    def test_actual_diagnostic_ranks_areas_and_dropouts(self):
        diag = run._diagnostic_summary(self.checks, self.rates)
        expected = {"": (13, 1, 23, 32, 36), "H": (13, 1, 11, 15, 24),
                    "B": (9, 5, 15, 20, 24), "M": (13, 1, 11, 15, 24)}
        sample = tuple(k for k in ("fixed_rates", "unbounded_rates", "independent_equality_checks_affected",
                                    "single_book_equality_shift_detected", "single_book_shift_tests"))
        for r in diag:
            if r["year"] == "ALL":
                self.assertEqual(r["statuses"], {"COMPATIBLE_UNDER_ASSUMPTIONS": 33})
                self.assertEqual(r["periods_with_unknown_rights"], 12)
                self.assertEqual(tuple(r[k] for k in sample), expected[r["omitted_model"]])
        zero = run._find(self.rates, 2019, 3, omitted_model="")
        self.assertEqual((zero["source_status"], zero["event_status"]), (UNKNOWN, STOP))
        self.assertEqual((zero["rank"], zero["augmented_rank"], zero["bounds_status"]), (0, 0, "UNBOUNDED"))
        self.assertEqual((zero["min_usd_per_share"], zero["max_usd_per_share"]), (F(0), None))

    def test_exact_residual_and_failure_after_one_cent_illustrate_non_imputation(self):
        p = next(p for p in self.periods if p.key[:2] == (2019, 2))
        original, _, _ = run.right_rows((p,))
        row = next(r for r in self.equations if r["year"] == 2019 and r["period"] == 2 and r["model"] == "B")
        self.assertEqual(row["nav_change_usd"] + row["exit_fee_usd"] - row["price_move_usd"]
                         - row["known_accrued_usd"], F(2639, 25))
        rate = run._find(self.rates, 2019, 2, omitted_model="")
        self.assertEqual(rate["min_usd_per_share"], F(91, 100))
        self.assertIsNone(original[1]["accrued_usd"])
        changed_h = replace(p.accounts[0], end_nav=p.accounts[0].end_nav + F(1, 100))
        changed = replace(p, accounts=(changed_h, *p.accounts[1:]))
        actual, _, _ = run.right_rows((changed,))
        self.assertEqual(actual, original)
        _, checks, _, _ = run.diagnose_period(changed, {r["model"]: r for r in original})
        self.assertEqual(checks[0]["status"], "INCONSISTENT_EQUALITIES")
        self.assertEqual(checks[1]["status"], "COMPATIBLE_UNDER_ASSUMPTIONS")

    def test_single_rhs_shift_criterion_on_all_affected_full_systems(self):
        detected = 0
        for period in self.periods:
            ref = run._find(self.checks, *period.key[:2], omitted_model="")
            missing = [p for p in period.positions if p.amounts[0] is None]
            if not missing:
                continue
            matrix = [tuple(p.quantity[i] for p in missing) for i in range(3)]
            rhs = tuple(run._find(self.equations, *period.key[:2], model=m)["rhs_usd"] for m in run.BOOKS)
            checked = []
            for i, m in enumerate(run.BOOKS):
                changed = tuple(v + (F(1, 100) if i == j else 0) for j, v in enumerate(rhs))
                if not solve(matrix, changed, len(missing)).linear_compatible:
                    checked.append(m)
            detected += len(checked)
            self.assertEqual("|".join(checked), ref["single_book_shift_detected"])
        self.assertEqual(detected, 32)

    def test_two_unknowns_share_rates_and_each_two_books_determine_them(self):
        scoped = [r for r in self.rates if (r["year"], r["period"]) == (2021, 4)]
        self.assertEqual(len(scoped), 8)
        amounts = {"CUSIP.00206R102": F(13, 25), "CUSIP.756109104": F(47, 200)}
        for r in scoped:
            self.assertEqual((r["rank"], r["augmented_rank"]), (2, 2))
            self.assertEqual((r["min_usd_per_share"], r["max_usd_per_share"]), (amounts[r["security_id"]],) * 2)
        for r in [r for r in self.checks if (r["year"], r["period"]) == (2021, 4)]:
            if r["omitted_model"]:
                self.assertEqual(r["independent_equality_checks"], 0)


class ProgramTests(unittest.TestCase):
    def test_reproducible_outputs_and_manuscript_from_new_target(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "output"
            run.run(ROOT, target)
            with (target / "rights.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 99)
            self.assertEqual(rows[1]["model"], "B")
            first = run._find(rows, "2019", "2", model="B")
            self.assertEqual(first["accrued_usd"], "")
            self.assertEqual(first["known_accrued_usd"], "33507/200")
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["actual_cash_availability"], UNKNOWN)
            self.assertFalse(report["rate_inference_used_in_rights"])
            chapter = (target / "section.md").read_text(encoding="utf-8")
            self.assertIn("105,56", chapter)
            self.assertIn("32 из 36", chapter)
            self.assertEqual(len(list(target.iterdir())), 13)

    def test_cli_writes_stop_on_hash_conflict(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            p = root / run.R90
            p.mkdir(parents=True)
            relative = run.R90 / "changed.csv"
            (root / relative).write_text("wrong\n", encoding="utf-8")
            (p / "sol_3.sha256").write_text(f"{'0' * 64}  {relative}\n", encoding="utf-8")
            target = root / "output"
            proc = subprocess.run([sys.executable, "-I", "-B", str(ROLE / "run.py"), str(root), str(target)],
                                  capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 1)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], STOP)
            self.assertEqual(report["issues"], [{"key": relative.as_posix(), "reason": "INPUT_HASH_MISMATCH"}])


if __name__ == "__main__":
    unittest.main()
