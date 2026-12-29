from collections import Counter
import csv
from fractions import Fraction as F
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
ROOT = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from ledger import (KEY, MODELS, SCREEN, SOURCE_STOCKS, UNKNOWN, WINDOWS, YEARS, Balances, InputError,
                    assemble, compare_sign, percent, relations, shares, usd)
import run


def balance(cash, sales, rights, equity):
    parts = tuple(map(F, (cash, sales, rights, equity)))
    return Balances(*parts, sum(parts))


class ArithmeticTests(unittest.TestCase):
    def test_exact_finite_dollars_without_exponent_or_fraction(self):
        value = F(7, 2**128)
        text = usd(value)
        self.assertNotIn("/", text)
        self.assertNotIn("E", text)
        self.assertEqual(F(text), value)
        self.assertEqual(usd(F(-239013, 100000)), "-2.39013")
        self.assertEqual(usd(F(0)), "0")
        self.assertIsNone(usd(None))
        with self.assertRaisesRegex(InputError, "NO_FINITE_DECIMAL_USD"):
            usd(F(1, 3))

    def test_share_percent_rounds_only_at_output(self):
        values = balance(1, 2, 1, 2)
        pieces = shares(values)
        self.assertEqual(pieces, (F(1, 6), F(1, 3), F(1, 6), F(1, 3)))
        self.assertEqual(sum(pieces), 1)
        self.assertEqual(percent(pieces[0]), "16.666666666667")
        self.assertIsNone(percent(None))

    def test_sign_uses_exact_numbers_and_separates_ties(self):
        self.assertEqual(compare_sign(F(1, 10**30), -1), "OPPOSITE")
        self.assertEqual(compare_sign(F(0), -1), "COMPONENT_ZERO")
        self.assertEqual(compare_sign(F(0), 0), "BOTH_ZERO")
        self.assertEqual(compare_sign(F(-1), 0), "NAV_ZERO")
        self.assertEqual(relations(balance(-4, 4, 2, 2)), ("OPPOSITE", "COMPONENT_ZERO", "ALIGNED"))

    def test_signed_changes_maintain_accounting_identity(self):
        start = balance(2, 9, 0, 100)
        end = balance(11, 0, 0, 98)
        different = end.minus(start)
        self.assertEqual(different, Balances(F(9), F(-9), F(0), F(-2), F(-2)))
        self.assertEqual(relations(different), ("OPPOSITE", "COMPONENT_ZERO", "COMPONENT_ZERO"))

    def test_exact_transfer_pattern_does_not_identify_a_payment(self):
        example = run.claim_diagnostic(balance(10, -10, 0, -2))
        self.assertEqual(example["total_stock_test"], "CONSISTENT_WITH_RECLASSIFICATION")
        self.assertEqual(example["cause_status"], UNKNOWN)
        self.assertTrue(example["cash_matches_total_drop"])

    def test_mixed_claim_movement_and_no_net_decrease_have_separate_status(self):
        example = run.claim_diagnostic(balance(10, -12, 2, 1))
        self.assertEqual(example["total_stock_test"], "NET_MATCH_WITH_GROWING_COMPONENT")
        self.assertEqual(example["cause_status"], UNKNOWN)
        example = run.claim_diagnostic(balance(1, -3, 5, 1))
        self.assertEqual(example["total_stock_test"], "NO_TOTAL_CLAIM_DECREASE")
        self.assertTrue(example["sales_down"])
        self.assertFalse(example["total_claims_down"])

    def test_mismatching_claim_changes_and_no_claim_decrease(self):
        example = run.claim_diagnostic(balance(4, -10, 0, -2))
        self.assertEqual(example["total_stock_test"], "NET_CASH_AND_CLAIM_CHANGES_DIFFER")
        self.assertEqual(example["cause_status"], UNKNOWN)
        self.assertIsNone(run.claim_diagnostic(balance(-8, 0, 1, 3)))


class PinnedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archives = run.load(ROOT)
        cls.daily_books, cls.daily_pairs, cls.claims = [], [], []
        cls.screen, cls.book_windows, cls.pair_windows, cls.date_counts = [], [], [], []
        for archive in cls.archives:
            books, pairs, claims = run.daily_tables(archive)
            for dst, batch in zip((cls.daily_books, cls.daily_pairs, cls.claims), (books, pairs, claims), strict=True):
                dst.extend(batch)
            tables = run.window_tables(archive, books, pairs, claims)
            for dst, batch in zip((cls.screen, cls.book_windows, cls.pair_windows, cls.date_counts),
                                  tables, strict=True):
                dst.extend(batch)

    @staticmethod
    def inputs():
        daily = run.read_csv(ROOT, run.DAILY, ("year", "date", "model", *SOURCE_STOCKS))
        grid = run.read_csv(ROOT, run.GRID, ("year", "period", "model", "kind", "start", "end", "transitions",
                                                  "start_usd", "end_usd"))
        return daily, grid

    def test_manifest_and_all_year_core_closes(self):
        self.assertEqual(len(run.verify_inputs(ROOT)["sha256"]), 8)
        self.assertEqual([len(a.dates) for a in self.archives], [253, 254, 253])
        self.assertEqual([a.windows[1].transitions for a in self.archives], [231, 231, 230])
        self.assertEqual([a.dates[-1] for a in self.archives], ["2019-12-31", "2020-12-31", "2021-12-31"])
        self.assertEqual(len(self.daily_books), 2280)

    def test_same_calendar_date_is_distinct_by_year_start(self):
        end = run._find(self.daily_books, year=2019, date="2019-12-31", model="H")
        initial = run._find(self.daily_books, year=2020, date="2019-12-31", model="H")
        self.assertEqual(end["nav_usd"], F("119347.619602"))
        self.assertEqual(initial["nav_usd"], F(100000))
        self.assertNotEqual(end["cash_usd"], initial["cash_usd"])
        self.assertEqual(initial["period"], "START")
        self.assertIsNone(initial["delta_nav_usd"])

    def test_duplicate_archive_or_schedule_key_stops(self):
        daily, grid = self.inputs()
        with self.assertRaisesRegex(InputError, "DUPLICATE_ARCHIVE_KEY"):
            assemble([*daily, daily[0]], grid)
        with self.assertRaisesRegex(InputError, "DUPLICATE_WINDOW_KEY"):
            assemble(daily, [*grid, grid[0]])

    def test_missing_one_book_close_or_all_books_at_one_close_stops(self):
        daily, grid = self.inputs()
        i = next(i for i, r in enumerate(daily) if r["year"] == "2019" and r["date"] == "2019-01-03")
        with self.assertRaisesRegex(InputError, "INCOMPLETE_SHARED_DAILY_DATES"):
            assemble(daily[:i] + daily[i + 1:], grid)
        complete_loss = [r for r in daily if (r["year"], r["date"]) != ("2019", "2019-01-03")]
        with self.assertRaisesRegex(InputError, "WINDOW_TRANSITION_COUNT_MISMATCH"):
            assemble(complete_loss, grid)

    def test_missing_numeric_description_and_bad_nav_fail_closed(self):
        daily, grid = self.inputs()
        missing = {**daily[0], "settled_cash_usd": ""}
        with self.assertRaisesRegex(InputError, "INVALID_OR_MISSING_USD"):
            assemble([missing, *daily[1:]], grid)
        mismatch = {**daily[0], "settled_cash_usd": "99999.99"}
        with self.assertRaisesRegex(InputError, "NAV_COMPONENT_MISMATCH"):
            assemble([mismatch, *daily[1:]], grid)

    def test_schedule_missing_key_and_wrong_nav_are_refused(self):
        daily, grid = self.inputs()
        with self.assertRaisesRegex(InputError, "MISSING_WINDOW_KEY"):
            assemble(daily, grid[1:])
        mismatched = {**grid[0], "end_usd": "99999"}
        with self.assertRaisesRegex(InputError, "WINDOW_NAV_MISMATCH"):
            assemble(daily, [mismatched, *grid[1:]])

    def test_screen_exact_header_values_and_order(self):
        expected = [(year, window, model) for year in YEARS for window in WINDOWS for model in MODELS]
        self.assertEqual([(r["year"], r["window"], r["model"]) for r in self.screen], expected)
        indexed = {(r["year"], r["date"], r["model"]): r for r in self.daily_books}
        self.assertEqual(len(self.screen), 135)
        for row in self.screen:
            source = indexed[row["year"], row["end"], row["model"]]
            self.assertEqual(tuple(row), SCREEN)
            self.assertEqual(tuple(row[k] for k in SCREEN[-5:]), tuple(source[k] for k in SCREEN[-5:]))
            self.assertEqual(sum(row[k] for k in SCREEN[-5:-1]), row["nav_usd"])

    def test_screen_start_and_close_are_right_anchors(self):
        cell = run._find(self.screen, year=2020, window="YEAR", model="B")
        self.assertEqual((cell["start"], cell["end"]), ("2019-12-31", "2020-12-31"))
        self.assertEqual(cell["nav_usd"], F("119590.087005"))
        inner = run._find(self.screen, year=2020, window="CORE", model="B")
        self.assertEqual((inner["start"], inner["end"]), ("2020-01-02", "2020-12-01"))
        self.assertEqual(inner["nav_usd"], F("119693.087005"))

    def test_every_day_belongs_to_one_right_closed_period_and_edges_partition(self):
        for a in self.archives:
            phases = a.phases()
            self.assertEqual(phases[0], "START")
            expected = Counter({w.code: w.transitions for w in a.windows[2:]})
            self.assertEqual(Counter(phases[1:]), expected)
            self.assertEqual(sum(expected.values()), a.windows[0].transitions)
        for y in YEARS:
            rows = {r["window"]: r for r in self.date_counts if r["year"] == y and r["pair"] == "B-H"
                    and r["measure"] == "level"}
            for metric in ("dates", "cash_opposite", "sales_aligned", "claims_aligned"):
                self.assertEqual(rows["YEAR"][metric], sum(rows[w][metric] for w in ("0", "CORE", "12")))

    def test_pair_dollar_changes_telescope_over_year_with_both_edges(self):
        for y in YEARS:
            for a, b in run.PAIRS:
                label = f"{a}-{b}"
                rows = {r["window"]: r for r in self.pair_windows if r["year"] == y and r["pair"] == label}
                for claim in ("cash", "sales", "rights", "equity", "nav"):
                    field = f"change_gap_{claim}_usd"
                    full = rows["YEAR"][field]
                    self.assertEqual(full, sum(rows[w][field] for w in ("0", "CORE", "12")))
                    self.assertEqual(rows["CORE"][field], sum(rows[str(i)][field] for i in range(1, 12)))
                self.assertEqual(rows["CORE"]["end_gap_nav_usd"] - rows["CORE"]["start_gap_nav_usd"],
                                 rows["CORE"]["change_gap_nav_usd"])

    def test_daily_levels_use_fixed_denominators_and_same_dates_for_rescue(self):
        selections = {w: run._join_counts([r for r in self.date_counts if r["window"] == w and r["measure"] == "level"])
                      for w in run.VIEWS}
        expected = {"YEAR": (2271, 1300, 63), "CORE": (2076, 1164, 59),
                    "0": (9, 0, 0), "12": (186, 136, 4)}
        for w, target in expected.items():
            r = selections[w]
            self.assertEqual((r["dates"], r["cash_opposite"], r["sales_aligned"]), target)
            self.assertEqual(r["sales_aligned"], r["claims_aligned"])
            self.assertEqual(r["rights_new_alignment"], 0)
            self.assertEqual(r["cash_opposite_pct"], F(r["cash_opposite"], r["dates"]))

    def test_window_endpoints_and_pair_gap_changes_are_distinct(self):
        end = run._window_stats(self.pair_windows, "CORE", "end_level_")
        changes = run._window_stats(self.pair_windows, "CORE", "window_change_")
        annual = run._window_stats(self.pair_windows, "YEAR", "end_level_")
        inside = run._window_stats(self.pair_windows, "INTERIOR", "end_level_")
        self.assertEqual((end["cash_opposite"], changes["cash_opposite"], annual["cash_opposite"]),
                         (3, 2, 7))
        self.assertEqual((inside["cash_opposite"], inside["observations"]), (36, 99))

    def test_dated_sales_reclassification_changes_level_sign(self):
        row = run._find(self.daily_pairs, year=2019, date="2019-06-03", pair="H-M")
        self.assertEqual(row["gap_cash_usd"], F("-999.349446"))
        self.assertEqual(row["gap_sales_usd"], F("1267.529627"))
        self.assertEqual(row["gap_nav_usd"], F("92.777681"))
        self.assertEqual(tuple(row[f"level_{m}_vs_nav"] for m in run.COMPARATORS),
                         ("OPPOSITE", "ALIGNED", "ALIGNED"))

    def test_rights_change_the_sign_of_daily_gap_changes_on_common_set(self):
        rows = [r for r in self.date_counts if r["window"] == "YEAR" and r["measure"] == "daily_change"]
        all_year = run._join_counts(rows)
        self.assertEqual((all_year["cash_opposite"], all_year["sales_aligned"], all_year["claims_aligned"]),
                         (219, 16, 36))
        self.assertEqual((all_year["rights_new_alignment"], all_year["rights_undo_alignment"],
                          all_year["claims_tied"]), (24, 4, 140))
        row = run._find(self.daily_pairs, year=2019, date="2019-06-28", pair="B-H")
        self.assertEqual(row["delta_gap_cash_usd"], F("135.125"))
        self.assertEqual(row["delta_gap_sales_usd"], F(0))
        self.assertEqual(row["delta_gap_rights_usd"], F("-179.75"))
        self.assertEqual(row["delta_gap_cash_claims_usd"], F("-44.625"))

    def test_within_book_changes_are_opposite_on_year_and_core(self):
        self.assertEqual(run._window_stats(self.book_windows, "YEAR", "change_")["cash_opposite"], 9)
        self.assertEqual(run._window_stats(self.book_windows, "CORE", "change_")["cash_opposite"], 9)
        self.assertEqual(run._window_stats(self.book_windows, "INTERIOR", "change_")["cash_opposite"], 55)
        end = run._find(self.book_windows, year=2020, window="12", model="B")
        self.assertEqual((end["delta_cash_usd"], end["delta_nav_usd"]), (F("66947.019172"), F(-103)))

    def test_claim_decreases_count_match_mismatch_and_preserve_unknown(self):
        counts = run._claim_counts(self.claims)
        self.assertEqual(tuple(counts[k] for k in ("any_claim_decrease", "sales_decrease", "rights_decrease",
                                                  "total_claims_decrease", "total_decrease_cash_matches",
                                                  "total_decrease_net_mismatch")), (335, 99, 249, 288, 246, 42))
        self.assertEqual(set(r["cause_status"] for r in self.claims), {UNKNOWN})
        b = run._find(self.claims, year=2019, date="2019-02-06", model="B")
        h = run._find(self.claims, year=2019, date="2019-02-06", model="H")
        self.assertEqual((b["delta_cash_with_total_claims_usd"], h["delta_cash_with_total_claims_usd"]),
                         (F(0), F("83.6")))
        self.assertEqual(h["delta_equity_usd"] + h["delta_cash_with_total_claims_usd"], h["delta_nav_usd"])


class ProgramTests(unittest.TestCase):
    def test_run_output_is_complete_and_screen_contract_is_exact(self):
        with tempfile.TemporaryDirectory() as work:
            target = Path(work) / "output"
            run.run(ROOT, target)
            self.assertEqual(len(list(target.iterdir())), 10)
            with (target / "screen.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                screen = list(reader)
                self.assertEqual(tuple(reader.fieldnames), SCREEN)
            self.assertEqual(len(screen), 135)
            self.assertTrue(all("/" not in r[k] and "E" not in r[k] for r in screen for k in SCREEN[-5:]))
            self.assertEqual(tuple(screen[0][k] for k in KEY), ("2019", "YEAR", "2018-12-31", "2019-12-31"))
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["actual_spendable_cash"], UNKNOWN)
            chapter = (target / "section.md").read_text(encoding="utf-8")
            self.assertIn("1300/2271", chapter)
            self.assertIn("66947,019172", chapter)

    def test_cli_writes_stop_on_input_hash_conflict(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            p = root / run.R91
            p.mkdir(parents=True)
            relative = run.R91 / "changed.csv"
            (root / relative).write_text("wrong\n", encoding="utf-8")
            (p / "sol_3.sha256").write_text(f"{'0' * 64}  {relative}\n", encoding="utf-8")
            target = root / "output"
            proc = subprocess.run([sys.executable, "-I", "-B", str(ROLE / "run.py"), str(root), str(target)],
                                  capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 1)
            report = json.loads((target / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["status"], "STOP")
            self.assertEqual(report["issues"], [{"key": relative.as_posix(), "reason": "INPUT_HASH_MISMATCH"}])


if __name__ == "__main__":
    unittest.main()
