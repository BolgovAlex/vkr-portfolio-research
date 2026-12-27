import json
import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from panel import first_rows
from run import analyze, generate, paired_rows
from section import render


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r80").is_dir())


class TapeEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables = analyze(REPO)
        cls.stats = {(row["year"], row["cohort"], row["side"], row["shift_bp"]): row for row in cls.summary["coverage"]}

    def test_calendar_and_scope(self):
        self.assertEqual(self.summary["input_counts"], {"calendar_rows": 1098, "first_sessions": 36, "paired_mark_keys": 1346,
                         "daily_rows_checked": 28404, "event_rows_checked": 438, "event_rows_stop_in_panel": 54,
                         "trading_transitions_each_start": 252})
        self.assertEqual((self.summary["active_signal_keys"], self.summary["former_signal_keys"],
                          self.summary["unknown_price_pairs"]), (576, 770, 17))
        for year, count, absent in (("2019", 405, 3), ("2020", 490, 1), ("2021", 451, 13)):
            with self.subTest(year=year):
                rows = self.tables[f"first_session_{year}.csv"]
                self.assertEqual(len(rows), count)
                self.assertEqual(len({(row["signal"], row["date"]) for row in rows}), 12)
                self.assertEqual(sum(row["cohort"] == "active" for row in rows), 192)
                unknown = [row for row in rows if row["price_pair_status"] == "UNKNOWN"]
                self.assertEqual(len(unknown), absent)
                for row in unknown:
                    self.assertEqual((row["cohort"], row["buy_base_status"], row["sell_base_status"]), ("former", "UNKNOWN", "UNKNOWN"))
                    self.assertIsNone(row["move_bp_of_signal_mark"])

    def test_initial_and_scenario_refusals_are_disjoint(self):
        buy, sell = (self.stats["2020", "active", side, 100] for side in ("buy", "sell"))
        self.assertEqual((buy["initial_pass_known"], buy["initial_refusal_known"], buy["new_refusal_known"]), (181, 11, 5))
        self.assertEqual((sell["initial_pass_known"], sell["initial_refusal_known"], sell["new_refusal_known"]), (188, 4, 2))
        for row in self.summary["coverage"]:
            expected_zero = row["shift_bp"] < 100 or row["year"] != "2020"
            if expected_zero:
                self.assertEqual(row["new_refusal_known"], 0)
        for year in ("2019", "2020", "2021"):
            for row in self.tables[f"sensitivity_{year}.csv"]:
                states = [row[f"status_at_{shift}_bp"] for shift in (0, 1, 10, 100)]
                self.assertEqual(row["base_status"], states[0])
                if row["base_status"] in ("INITIAL_REFUSAL", "UNKNOWN"):
                    self.assertTrue(all(status == row["base_status"] for status in states))
                elif "NEW_REFUSAL" in states:
                    self.assertTrue(all(status == "NEW_REFUSAL" for status in states[states.index("NEW_REFUSAL"):]))

    def test_coverage_denominators_and_sharp_missing_bounds(self):
        buy = self.stats["2020", "active", "buy", 100]
        sell = self.stats["2020", "active", "sell", 100]
        self.assertEqual(buy["fraction_among_all_lower"], Fraction(5, 192))
        self.assertEqual(buy["fraction_among_initial_pass_known"], Fraction(5, 181))
        self.assertEqual(sell["fraction_among_all_upper"], Fraction(2, 192))
        self.assertEqual(sell["fraction_among_initial_pass_known"], Fraction(2, 188))
        former = self.stats["2020", "former", "buy", 100]
        self.assertEqual((former["fraction_among_all_lower"], former["fraction_among_all_upper"]),
                         (Fraction(5, 298), Fraction(6, 298)))
        self.assertEqual((former["fraction_among_initial_pass_lower"], former["fraction_among_initial_pass_upper"]),
                         (Fraction(5, 288), Fraction(6, 288)))
        self.assertEqual(self.stats["2021", "former", "sell", 100]["fraction_among_all_upper"], Fraction(13, 259))
        self.assertEqual(self.stats["2021", "former", "sell", 0]["fraction_among_all_upper"], 0)

    def test_exact_cents_and_tie_order_for_extremes(self):
        samples = {(row["scope"], row["case"], row["side"]): row for row in self.summary["extrema"]}
        cheap = samples["active", "cheapest_close", "buy"]
        costly = samples["active", "most_expensive_close", "buy"]
        self.assertEqual((cheap["close_cents"], cheap["date"], cheap["security_id"]),
                         (2440, "2021-12-01", "CUSIP.65473P105"))
        self.assertEqual((costly["close_cents"], costly["date"], costly["security_id"]),
                         (247104, "2020-06-01", "CUSIP.023135106"))
        self.assertEqual((cheap["one_cent_bp"], costly["one_cent_bp"]), (Fraction(10_000, 2440), Fraction(10_000, 247104)))
        self.assertEqual((cheap["actual_adverse_ticks_at_1_bp"], costly["actual_adverse_ticks_at_1_bp"]), (1, 25))
        touch = samples["active", "first_touch", "sell"]
        self.assertEqual((touch["touch_bp"], touch["touch_cents"], touch["next_adverse_tick_cents"], touch["first_integer_refusal_bp"]),
                         (Fraction(110_000, 1439), 2856, 2855, 77))
        self.assertEqual((touch["touch_status"], touch["next_adverse_tick_status"]), ("PASS", "NEW_REFUSAL"))

    def test_section_matches_exact_results(self):
        chapter = render(self.summary)
        for text in ("576 активных", "770 ранее активных", "110000/1439", "2,60%", "2,76%", "13/259", "247104"):
            self.assertIn(text, chapter)


class PanelBoundaryTests(unittest.TestCase):
    def test_event_coverage_and_no_price_substitution(self):
        year, signal, day, issue = "2020", "2019-12-31", "2020-01-02", "SYNTHETIC_01"
        windows = {(year, signal): {"issues": {issue: "1"}, "days": [day], "execution": day}}
        mark = {"year": year, "signal": signal, "security_id": issue, "ordinal": "1", "rows": "0", "status": "UNKNOWN",
                "reason": "ABSENT", "cents": ""}
        close = dict(mark, date=day, rows="1", status="CONDITIONAL", reason="OK", cents="100", event_rows="1")
        event = {"year": year, "signal": signal, "date": day, "security_id": issue, "kind": "splits", "status": "STOP",
                 "trading": "1", "rows": "1"}
        detail = first_rows([mark], [close], [event], windows)
        first, sides = paired_rows(detail)
        self.assertEqual(first[0]["event_dependency_status"], "STOP")
        self.assertIsNone(first[0]["mark_cents"])
        self.assertEqual(first[0]["close_cents"], 100)
        self.assertEqual((sides[0]["price_at_1_bp_cents"], sides[0]["status_at_1_bp"]), (101, "UNKNOWN"))
        self.assertEqual((sides[1]["price_at_1_bp_cents"], sides[1]["status_at_1_bp"]), (99, "UNKNOWN"))
        with self.assertRaisesRegex(ValueError, "счетчик событий"):
            first_rows([mark], [close], [], windows)
        with self.assertRaisesRegex(ValueError, "лишний"):
            first_rows([mark], [dict(close, date="2020-01-03")], [event], windows)

    def test_missing_manifest_produces_scoped_stop(self):
        with TemporaryDirectory() as repo, TemporaryDirectory() as target:
            with self.assertRaisesRegex(ValueError, "tape.sha256"):
                generate(Path(repo), Path(target))
            results = json.loads((Path(target) / "summary.json").read_bytes())
            self.assertEqual((results["input_status"], results["dependent_limit_checks"]), ("STOP", "UNKNOWN"))


if __name__ == "__main__":
    unittest.main()
