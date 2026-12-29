"""Авторские проверки поправки, полноты входа и границ резерва"""

import csv
import unittest
from dataclasses import replace
from fractions import Fraction as F
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

from account import ARCHIVE, BP, PRACTICAL, RATES, CashLine, Totals, cash_bound, drawdown, practical_band
from calculator import funding, packet_steps, value_at_rates
from data import PAIRS, YEARS, load
from run import generate, run, summarize


ROOT = Path(__file__).resolve().parents[5]


class ExactFormulaTest(unittest.TestCase):
    def test_return_old_fee_once_and_charge_both_sides(self):
        flow = Totals(F(140), F(60), F(6, 100))
        self.assertEqual(flow.correction(F(0)), F(6, 100))
        self.assertEqual(flow.correction(ARCHIVE), 0)
        self.assertEqual(flow.correction(F(10, BP)), F(-14, 100))

    def test_cash_boundary_includes_touch_and_excludes_next_unit(self):
        prior = Totals(F(20), F(10), F(9, 1000))
        line = CashLine("2020-03-31", F("20.041"), F(20), prior)
        bound = cash_bound([line], complete=True)
        self.assertEqual((bound.kind, bound.upper, bound.binding), ("CAPPED", F(10, BP), (line.signal,)))
        rate = F(10, BP)
        self.assertEqual(line.available(rate), line.reserve(rate))
        self.assertEqual(line.margin(rate + F(1, 50_000_000)), F(-1, 1_000_000))

    def test_zero_slope_empty_unbounded_and_incomplete(self):
        zero = CashLine("2020-01-31", F(0), F(0), Totals())
        deficit = replace(zero, signal="2020-02-28", original_cash=F(-1))
        self.assertEqual(cash_bound([zero], True).kind, "UNBOUNDED")
        self.assertEqual(cash_bound([zero], False).kind, "UNKNOWN")
        self.assertEqual(cash_bound([zero, deficit], False).kind, "EMPTY")
        self.assertEqual(cash_bound([zero, deficit], True).binding, (deficit.signal,))
        at_initial = CashLine("2020-03-31", F(20), F(20), Totals())
        self.assertEqual(cash_bound([zero, at_initial], True).upper, 0)
        self.assertLess(at_initial.margin(F(1, BP)), 0)

    def test_tied_binding_signals_and_positive_intercept(self):
        first = CashLine("2020-01-31", F(110), F(100), Totals())
        second = CashLine("2020-02-28", F(55), F(50), Totals())
        loose = CashLine("2020-03-31", F(60), F(50), Totals())
        bound = cash_bound([first, second, loose], complete=True)
        self.assertEqual(bound.upper, F(1, 10))
        self.assertEqual(bound.binding, (first.signal, second.signal))

    def test_practical_band_at_both_exact_thresholds(self):
        unit = F(1, 10**65)
        self.assertEqual(practical_band(PRACTICAL), "AT_POSITIVE")
        self.assertEqual(practical_band(PRACTICAL + unit), "ABOVE_POSITIVE")
        self.assertEqual(practical_band(PRACTICAL - unit), "BETWEEN")
        self.assertEqual(practical_band(1 / PRACTICAL), "AT_NEGATIVE")
        self.assertEqual(practical_band(1 / PRACTICAL - unit), "BELOW_NEGATIVE")
        self.assertEqual(practical_band(1 / PRACTICAL + unit), "BETWEEN")

    def test_drawdown_includes_start_and_keeps_first_at_tie(self):
        values = [("0", F(10)), ("1", F(8)), ("2", F(10)), ("3", F(8)), ("4", F(11))]
        risk = drawdown(values)
        self.assertEqual((risk.value, risk.peak, risk.trough), (F(1, 5), "0", "1"))
        with self.assertRaisesRegex(ValueError, "Неположительная стоимость"):
            drawdown([*values, ("5", F(0))])


class PinnedArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.books = load(ROOT)
        cls.tables = generate(cls.books)
        cls.summary = summarize(ROOT, cls.tables)

    def test_daily_identity_and_positive_values_at_all_rates(self):
        self.assertEqual(len(self.tables["daily"]), 2280)
        self.assertEqual(self.summary["daily_archive_3bp_equal"], 2280)
        self.assertEqual(self.summary["count_positive_closes_by_rate_bp"], dict.fromkeys(RATES, 2280))
        for year in YEARS:
            for book in ("B", "H", "M"):
                dates = [r for r in self.tables["daily"] if (r["year"], r["model"]) == (year, book)]
                self.assertEqual({dates[0][f"nav_at_{bp}bp_usd_exact"] for bp in RATES}, {"100000"})
                self.assertEqual(dates[0]["cumulative_archived_fee_usd_exact"], "0")
                self.assertEqual(dates[-1]["date"][:7], f"{year}-12")
                if year == "2020":
                    self.assertEqual(dates[-1]["date"], "2020-12-31")

    def test_months_telescope_and_dd_is_daily(self):
        year = next(r for r in self.tables["annual_pairs"] if (r["year"], r["pair"], r["rate_bp"]) == ("2020", "B-M", 10))
        months = [r for r in self.tables["monthly_pairs"] if (r["year"], r["pair"], r["rate_bp"]) == ("2020", "B-M", 10)]
        self.assertEqual([r["month"] for r in months], list(range(1, 13)))
        self.assertEqual(prod(F(r["relative_growth_q"]) for r in months), F(11896605335, 11559670743))
        self.assertEqual(F(year["annual_relative_q"]), F(11896605335, 11559670743))
        self.assertEqual(year["mean_bp"], "23.942260879891")
        self.assertEqual(F(year["dd_diff_q"]), F(46073336, 472626273) - F(1146684548, 10359775595))
        draw = next(r for r in self.tables["annual_books"] if (r["year"], r["model"], r["rate_bp"]) == ("2020", "B", 10))
        self.assertEqual((draw["drawdown_peak"], draw["drawdown_trough"]), ("2020-02-14", "2020-03-23"))

    def test_pair_sign_changes_only_at_detected_auxiliary_grid_points(self):
        change = [r for r in self.tables["annual_pairs"] if r["practical_changed_from_previous_rate"]]
        self.assertEqual([(r["year"], r["pair"], r["rate_bp"]) for r in change],
                         [("2019", "H-M", 50), ("2021", "H-M", 25)])
        for row in self.tables["annual_pairs"]:
            if row["pair"] == "B-M":
                self.assertEqual(row["sign"], "+" if row["year"] == "2020" else "-")

    def test_cash_witness_exact_at_10bp_on_prior_only(self):
        witness = self.summary["positive_BM_with_deficit_at_10bp"]
        self.assertEqual(witness["M_funding"], "ALL_COVERED")
        self.assertEqual(witness["cash_limits"]["B"], str(F(26809, 41298680)))
        self.assertEqual(F(witness["annual"]["annual_end_gap_usd_exact"]), F("3369.345920"))
        packet = witness["packet"]
        self.assertEqual((packet["signal"], packet["execution"]), ("2020-10-30", "2020-11-02"))
        self.assertEqual(F(packet["prior_gross_usd_exact"]), F("715360.73"))
        self.assertEqual(F(packet["prior_archived_fee_usd_exact"]), F("214.608219"))
        self.assertEqual(F(packet["signal_correction_usd_exact"]), F("-500.752511"))
        self.assertEqual(F(packet["adjusted_signal_cash_usd_exact"]), F("52497.924270"))
        self.assertEqual(F(packet["reserve_usd_exact"]), F("52619.677110"))
        self.assertEqual(F(packet["margin_usd_exact"]), F("-121.752840"))
        last = next(r for r in self.tables["packets"] if (r["year"], r["model"], r["rate_bp"], r["month"]) == ("2020", "B", 10, 12))
        self.assertEqual(last["sequence_status"], "STATIC_ONLY_AFTER_DEFICIT")

    def test_exact_cap_binding_date_and_deficit_counts(self):
        book = self.books["2020", "B"]
        steps = packet_steps(book)
        lines = [step.cash for step in steps if step.cash is not None]
        cap = cash_bound(lines, complete=True)
        assert cap.upper is not None
        self.assertEqual(cap.binding, ("2020-11-30",))
        self.assertTrue(all(line.margin(cap.upper) >= 0 for line in lines))
        self.assertEqual([line.signal for line in lines if line.margin(cap.upper) == 0], ["2020-11-30"])
        self.assertEqual(self.summary["deficit_books_by_rate_bp"], {0: 0, 3: 0, 5: 0, 10: 5, 25: 9, 50: 9})
        self.assertEqual(self.summary["missing_by_year"], {"2019": "2", "2020": "23", "2021": "0"})
        self.assertEqual(self.summary["spendability"], "UNKNOWN")

    def test_fee_mismatch_stops_path_but_current_signal_uses_prior(self):
        book = self.books["2020", "B"]
        packet = book.packets[5]
        assert packet.fees is not None
        edited = replace(book, packets={**book.packets, 5: replace(packet, fees=packet.fees + F(1, 10**6))})
        steps = packet_steps(edited)
        self.assertIsNotNone(steps[4].cash)
        self.assertIsNone(steps[5].cash)
        _, paths = value_at_rates(edited, steps)
        self.assertEqual({path.issue.status for path in paths.values() if path.issue}, {"STOP"})
        issue = paths[3].issue
        assert issue is not None
        self.assertIn("ARCHIVE_3BP_MISMATCH_05", issue.reason)

    def test_missing_cash_does_not_invalidate_valuation(self):
        book = self.books["2020", "B"]
        missing = replace(book, packets={**book.packets, 1: replace(book.packets[1], signal_cash=None)})
        steps = packet_steps(missing)
        _, paths = value_at_rates(missing, steps)
        first, cash, bound = funding(missing, steps)
        self.assertIsNone(paths[10].issue)
        self.assertEqual(bound["bound_kind"], "UNKNOWN")
        self.assertEqual((first[0]["cash_check"], first[0]["signal_cash_usd_exact"]), ("UNKNOWN", ""))
        self.assertEqual(first[1]["sequence_status"], "STATIC_ONLY_AFTER_UNKNOWN")
        at10 = next(r for r in cash if r["rate_bp"] == 10)
        self.assertEqual((at10["first_issue"], at10["first_known_deficit_signal"]), ("UNKNOWN", "2020-10-30"))

    def test_missing_packet_does_not_become_zero(self):
        book = self.books["2020", "B"]
        inputs = replace(book, packets={i: p for i, p in book.packets.items() if i != 4})
        steps = packet_steps(inputs)
        self.assertIsNotNone(steps[2].prior)
        self.assertIsNone(steps[4].prior)
        self.assertIsNone(steps[4].cash)
        _, paths = value_at_rates(inputs, steps)
        issue = paths[10].issue
        assert issue is not None
        self.assertEqual(issue.status, "UNKNOWN")
        self.assertIsNone(paths[10].growth)

    def test_missing_nonticket_day_keeps_other_pair_and_funding(self):
        book = self.books["2020", "B"]
        date = "2020-01-15"
        altered = replace(book, days={d: value for d, value in book.days.items() if d != date})
        _, paths = value_at_rates(altered, packet_steps(altered))
        issue = paths[3].issue
        assert issue is not None
        self.assertEqual(issue.reason, "DAILY_CALENDAR_INCOMPLETE")
        without_all_models = replace(altered, calendar=tuple(d for d in altered.calendar if d != date))
        _, paths_all = value_at_rates(without_all_models, packet_steps(without_all_models))
        issue_all = paths_all[3].issue
        assert issue_all is not None
        self.assertEqual(issue_all.reason, "MONTH_CALENDAR_INCOMPLETE_01")
        result = generate({**self.books, ("2020", "B"): altered})
        year_rows = [r for r in result["panel"] if r["year"] == "2020"]
        self.assertEqual([(r["pair"], r["status"]) for r in year_rows], [("B-M", "UNKNOWN"), ("B-H", "UNKNOWN"), ("H-M", "OK")])
        self.assertEqual(year_rows[0]["missing_left"], "8")
        self.assertEqual(year_rows[0]["mean_10_bp"], "")
        bound = next(r for r in result["cash_limits"] if (r["year"], r["model"]) == ("2020", "B"))
        self.assertEqual(bound["rate_max_q"], str(F(26809, 41298680)))

    def test_nonpositive_mark_stops_only_affected_rate(self):
        book = self.books["2020", "B"]
        date = "2020-01-15"
        values = dict(book.days)
        values[date] = F(1)
        edited = replace(book, days=values)
        _, paths = value_at_rates(edited, packet_steps(edited))
        self.assertIsNone(paths[3].issue)
        self.assertEqual(paths[50].first_nonpositive, date)
        issue = paths[50].issue
        assert issue is not None
        self.assertEqual(issue.reason, "NONPOSITIVE_ADJUSTED_NAV")
        self.assertIsNone(paths[50].risk)

    def test_output_panel_contract_and_precision(self):
        with TemporaryDirectory() as temp:
            out = Path(temp) / "result"
            run(ROOT, out)
            with (out / "panel.csv").open(newline="", encoding="utf-8") as file:
                reader = csv.DictReader(file)
                names = reader.fieldnames or []
                rows = list(reader)
        self.assertEqual(names[:4], ["year", "pair", "status", "reason"])
        self.assertEqual([(row["year"], row["pair"]) for row in rows],
                         [(y, f"{left}-{right}") for y in YEARS for left, right in PAIRS])
        for row in rows:
            self.assertEqual(row["status"], "OK")
            for key in ("mean_bp", "mean_10_bp"):
                self.assertRegex(row[key], r"^-?\d+\.\d{12}$")
            for key in ("dd_diff_q", "dd_10_diff_q"):
                self.assertEqual(row[key], str(F(row[key])))


if __name__ == "__main__":
    unittest.main()
