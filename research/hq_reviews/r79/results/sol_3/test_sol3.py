"""Авторские проверки полного перечисления и границ учета R79."""

from dataclasses import replace
from fractions import Fraction
import importlib.util
from pathlib import Path
import sys
import unittest


def load_runner():
    spec = importlib.util.spec_from_file_location("r79_sol3_runner", Path(__file__).with_name("run.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


run = load_runner()
ROOT = Path(__file__).resolve().parents[5]


class Identification(unittest.TestCase):
    def test_exact_common_fraction_without_price_grid(self):
        outcome = run.identify(
            (1, 0, 1), (Fraction(3), Fraction(0), Fraction(6)),
            {"SYNTHETIC_01": (7, 0, 14), "SYNTHETIC_02": (7, 0, 15), "SYNTHETIC_03": (0, 0, 0)},
        )
        self.assertEqual((outcome["classification"], outcome["status"]), ("UNIQUE", "OK"))
        self.assertEqual(len(outcome["supports"]), 2)
        self.assertEqual(set(run.candidate_index(outcome)), {("SYNTHETIC_01", Fraction(3, 7))})

    def test_zero_amount_with_count_growth_and_zero_rate_are_kept(self):
        year, old, day = "2020", "2020-01-02", "2020-01-03"
        sessions, closes = {}, {}
        for model in run.MODELS:
            sessions[year, day, model] = run.Session(1 if model == "B" else 0, False)
            closes[year, old, model] = run.Close(0, Fraction(0), 0)
            closes[year, day, model] = run.Close(int(model == "B"), Fraction(0), int(model == "B"))
        held = {"SYNTHETIC_01": run.Holding((0, 5, 0), (0, 5, 0))}
        row, counts, amounts = run.make_transition(year, old, day, sessions, closes, held)
        self.assertEqual(row["growth_selection"], "GROWTH")
        outcome = run.identify(counts, amounts, run.phase_vectors(held, "pre"))
        self.assertEqual((outcome["classification"], outcome["rate_kind"]), ("UNIQUE", "ZERO"))
        self.assertEqual(set(run.candidate_index(outcome)), {("SYNTHETIC_01", Fraction(0))})
        another = run.identify(counts, amounts, {"SYNTHETIC_01": (0, 5, 0), "SYNTHETIC_02": (0, 7, 0)})
        self.assertEqual((another["classification"], another["rate_kind"]), ("AMBIGUOUS", "ZERO"))
        self.assertEqual(len(another["candidates"]), 2)

    def test_count_outside_range_preempts_other_checks(self):
        result = run.identify((1, -1, 2), (9, -1, 7), {"SYNTHETIC_01": (10, 0, 2)})
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["reason"], run.COUNT_REASON)
        self.assertEqual(result["failing_models"], ("B", "M"))

    def test_negative_amount_and_unheld_amount_are_separate_contradictions(self):
        registry = {"SYNTHETIC_01": (1, 0, 0)}
        negative = run.identify((1, 0, 0), (1, -1, 0), registry)
        no_count = run.identify((1, 0, 0), (1, 2, 0), registry)
        self.assertEqual((negative["reason"], negative["failing_models"]), (run.NEGATIVE_REASON, ("B",)))
        self.assertEqual((no_count["reason"], no_count["failing_models"]), (run.UNHELD_REASON, ("B",)))

    def test_missing_input_cannot_be_zero_or_confirm_event(self):
        outcome = run.identify((1, 0, 0), (None, 0, 0), {"SYNTHETIC_01": (1, 0, 0)})
        self.assertEqual((outcome["classification"], outcome["status"]), ("UNKNOWN", "UNKNOWN"))
        self.assertEqual(outcome["reason"], "MISSING_COUNT_OR_BALANCE")
        self.assertIsNone(run.order_differences(outcome, outcome, {}))

    def test_same_issue_with_new_implied_rate_changes_pair_set(self):
        held = {"SYNTHETIC_01": run.Holding((10, 0, 20), (5, 0, 10))}
        counts, amounts = (1, 0, 1), (20, 0, 40)
        pre = run.identify(counts, amounts, run.phase_vectors(held, "pre"))
        post = run.identify(counts, amounts, run.phase_vectors(held, "post"))
        changes = run.order_differences(pre, post, held)
        self.assertEqual(
            [(row["effect"], row["security_id"], row["rate_usd_per_share"], row["pre_H"], row["post_H"]) for row in changes],
            [("LOST", "SYNTHETIC_01", Fraction(2), 10, 5), ("GAINED", "SYNTHETIC_01", Fraction(4), 10, 5)],
        )

    def test_sale_to_zero_changes_the_count_pattern(self):
        held = {"SYNTHETIC_01": run.Holding((10, 0, 20), (0, 0, 20))}
        counts, amounts = (1, 0, 1), (20, 0, 40)
        pre = run.identify(counts, amounts, run.phase_vectors(held, "pre"))
        post = run.identify(counts, amounts, run.phase_vectors(held, "post"))
        self.assertEqual(post["reason"], run.SUPPORT_REASON)
        self.assertEqual([row["effect"] for row in run.order_differences(pre, post, held)], ["LOST"])


class ArchivedStarts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sessions, cls.closes, cls.holdings, cls.versions = run.read_tables(ROOT)
        cls.transitions, cls.tests, cls.changes, cls.issues = run.analyze(cls.sessions, cls.closes, cls.holdings)
        cls.summary = run.summarize(cls.transitions, cls.tests, cls.changes, cls.issues)

    def test_input_scope_and_independent_calendar_starts(self):
        self.assertEqual(set(self.versions["sha256"]), {
            (run.R79 / "ledger.sha256").as_posix(), run.DAILY.as_posix(), run.HOLDINGS.as_posix(), run.SESSIONS.as_posix(),
        })
        self.assertEqual(len(self.sessions), 2280)
        self.assertEqual(sum(map(len, self.holdings.values())), 10660)
        self.assertEqual(len(self.transitions), 757)
        for year in run.YEARS:
            first = next(row for row in self.transitions if row["year"] == year)
            self.assertEqual(first["previous_date"], f"{int(year) - 1}-12-31")
        self.assertEqual(self.issues, [])

    def test_every_growth_date_selected_and_classified_by_year(self):
        expected = {
            "2019": (41, 24, 9, 8),
            "2020": (34, 17, 4, 13),
            "2021": (44, 29, 8, 7),
        }
        self.assertEqual(len(self.tests), 119)
        selected = [(r["year"], r["date"]) for r in self.transitions if r["growth_selection"] == "GROWTH"]
        self.assertEqual(selected, [(r["year"], r["date"]) for r in self.tests])
        for year, counts in expected.items():
            summary = self.summary["by_year"][year]
            pre = summary["pre"]
            self.assertEqual((summary["dates_with_count_growth"], pre["unique_positive"], pre["ambiguous_positive"], pre["incompatible"]), counts)

    def test_all_candidate_pairs_against_direct_equations(self):
        for test in self.tests:
            counts = test["count_change"]
            amounts = test["amount_change_usd"]
            day = self.holdings.get((test["year"], test["date"]), {})
            for phase in run.PHASES:
                expected = set()
                for security, holding in day.items():
                    q = getattr(holding, phase)
                    trial_rates = {Fraction(amount, n) for amount, n in zip(amounts, q) if n}
                    for rate in trial_rates:
                        if rate >= 0 and all(
                            (n > 0) == c and n * rate == amount for n, c, amount in zip(q, counts, amounts)
                        ):
                            expected.add((security, rate))
                with self.subTest(date=test["date"], phase=phase):
                    self.assertEqual(set(run.candidate_index(test[phase])), expected)
        self.assertEqual(self.summary["total"]["pre"]["candidate_security_rate_pairs"], 134)

    def test_archived_examples_of_uniqueness_and_ambiguity(self):
        witnesses = self.summary["representatives"]
        unique = witnesses["unique_positive"]
        self.assertEqual(unique["date"], "2019-02-14")
        candidate, = unique["pre"]["candidates"]
        self.assertEqual(
            (candidate["security_id"], candidate["shares"], candidate["rate_usd_per_share"]),
            ("CUSIP.26441C204", (115, 56, 115), Fraction(371, 400)),
        )
        ambiguous = witnesses["ambiguous_positive"]
        self.assertEqual(ambiguous["date"], "2019-06-14")
        self.assertEqual(
            set(run.candidate_index(ambiguous["pre"])),
            {("CUSIP.233331107", Fraction(189, 200)), ("CUSIP.30040W108", Fraction(14931, 29200))},
        )
        self.assertIsNone(witnesses["unique_zero"])
        self.assertIsNone(witnesses["ambiguous_zero"])

    def test_conflict_reason_certificate_and_scope(self):
        self.assertEqual(self.summary["total"]["pre"]["incompatibility_reasons"], {
            run.COUNT_REASON: 20, run.NEGATIVE_REASON: 3, run.UNHELD_REASON: 2, run.SUPPORT_REASON: 1, run.RATE_REASON: 2,
        })
        witness = self.summary["representatives"]["incompatible"][run.RATE_REASON]
        self.assertEqual(witness["date"], "2019-05-14")
        self.assertEqual(len(witness["pre"]["supports"]), 4)
        self.assertTrue(all(len(set(row["implied_rates_usd_per_share"])) > 1 for row in witness["pre"]["supports"]))
        self.assertEqual(witness["pre"]["status"], "STOP")
        self.assertEqual(self.summary["event_identity_real"], "UNKNOWN")

    def test_order_effect_absent_because_growth_and_executions_do_not_overlap(self):
        total = self.summary["total"]
        self.assertEqual(total["dates_with_fills_all"], 36)
        self.assertEqual(total["growth_dates_with_fills"], 0)
        self.assertEqual(total["growth_dates_with_changed_holdings"], 0)
        self.assertEqual(total["growth_dates_with_changed_candidate_pairs"], 0)
        self.assertEqual(total["timing_comparison_unknown"], 0)
        self.assertEqual(self.changes, [])
        self.assertEqual(total["pre"], total["post"])

    def test_calendar_gap_is_not_bridged(self):
        closes = dict(self.closes)
        del closes["2020", "2020-02-03", "B"]
        with self.assertRaises(run.InputStop) as failure:
            run.analyze(self.sessions, closes, self.holdings)
        self.assertEqual(failure.exception.issue["key"], "2020/2020-02-03/B")
        self.assertEqual(failure.exception.issue["dependent_status"], "UNKNOWN")

    def test_holding_break_stops_identification_from_that_date_only(self):
        changed_day = ("2020", "2020-08-03")
        holdings = dict(self.holdings)
        del holdings[changed_day]
        transitions, tests, _, issues = run.analyze(self.sessions, self.closes, holdings)
        self.assertEqual(len(transitions), 757)
        self.assertEqual(issues[0]["key"], "2020/2020-08-03")
        self.assertTrue(all(
            row["pre"]["status"] == "UNKNOWN" for row in tests if row["year"] == "2020" and row["date"] >= changed_day[1]
        ))
        self.assertTrue(any(row["year"] == "2021" and row["pre"]["status"] == "OK" for row in tests))

    def test_no_growth_excluded_without_losing_transition(self):
        selected = {(row["year"], row["date"]) for row in self.tests}
        self.assertEqual(sum(row["growth_selection"] == "NO_GROWTH" for row in self.transitions), 638)
        self.assertTrue(all(
            (row["year"], row["date"]) not in selected for row in self.transitions if row["growth_selection"] == "NO_GROWTH"
        ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
