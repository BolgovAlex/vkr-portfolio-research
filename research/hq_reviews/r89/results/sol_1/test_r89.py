"""Авторские проверки четырех направлений, циклов и пропусков"""

from collections import Counter
from fractions import Fraction as Q
from itertools import combinations
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from inputs import FORECASTS, MANIFEST, InputError, ObservedDay, Pair, forecast_pair, load_forecasts, load_manifest, load_outcomes
from missing import bound_day, directional_bounds
from order import CONTRASTS, Forecast, ForecastDay, build_graphs, model_graph, sign
from report import summary
from study import accuracy, average_return, deletions, ordering_change, pair_kind, return_days, return_delta, score_day
from tables import all_tables, decimal


ROOT = Path(__file__).resolve().parents[5]


def small_forecast(numbers=(80, 40, 80), means=(0, 0, 0)) -> ForecastDay:
    key = ("2021", "2021-08-31")
    securities = ("SYN_A", "SYN_B", "SYN_C")
    pairs = tuple(Forecast((*key, i, j, securities[i - 1], securities[j - 1]), (n, 120 - n),
                           (Q(m), -Q(m)), (0, 0))
                  for (i, j), n, m in zip(combinations(range(1, 4), 2), numbers, means, strict=True))
    return ForecastDay(key, securities, pairs)


def small_outcome(forecast: ForecastDay, values: tuple[Q | None, ...], horizon: bool = True) -> ObservedDay:
    pairs = []
    for row in forecast.pairs:
        i, j = row.key[2:4]
        a, b = values[i - 1], values[j - 1]
        known = a is not None and b is not None and horizon
        outcome = sign(a - b) if a is not None and b is not None and horizon else None
        state = "CONDITIONAL" if known else "UNKNOWN" if horizon else "NO_HORIZON"
        pairs.append(Pair(row, state, (a, b), outcome))
    return ObservedDay(forecast, "2021-09-01" if horizon else "", "2021-10-01" if horizon else "",
                       "22" if horizon else "", values, tuple(pairs))


class FormulaTests(unittest.TestCase):
    def test_swapping_issues_preserves_score_and_return_difference(self):
        key = ("2021", "2021-08-31", 1, 2, "SYN_A", "SYN_B")
        reverse = (*key[:4], key[5], key[4])
        first = Forecast(key, (72, 81), (Q(-1, 100), Q(-2, 100)), (0, 0))
        mirrored = Forecast(reverse, (48, 39), (Q(1, 100), Q(2, 100)), (0, 0))
        case = Pair(first, "CONDITIONAL", (Q(1, 100), Q(-1, 100)), 1)
        mirror = Pair(mirrored, "CONDITIONAL", (Q(-1, 100), Q(1, 100)), -1)
        self.assertEqual(mirrored.directions, tuple(-value for value in first.directions))
        self.assertEqual([1 + d * 1 for d in first.directions], [1 + d * -1 for d in mirrored.directions])
        self.assertEqual(return_delta(case, 1), 200)
        self.assertEqual(return_delta(case, 1), return_delta(mirror, 1))

    def test_half_score_and_separate_ties(self):
        sample = small_outcome(small_forecast((60, 40, 80)), (Q(0), Q(0), Q(1, 100)))
        counts = score_day(sample).counts[0]
        self.assertEqual((counts.known, counts.correct, counts.wrong), (3, 1, 1))
        self.assertEqual((counts.prediction_ties, counts.outcome_ties, counts.both_ties), (1, 1, 1))
        self.assertEqual(counts.fraction("accuracy"), Q(1, 2))
        self.assertEqual(pair_kind(0, 0), "BOTH_TIE")
        self.assertEqual(pair_kind(1, 0), "MEAN_TIE")
        self.assertEqual(pair_kind(1, -1), "STRICT_CONFLICT")

    def test_no_coverage_has_no_accuracy(self):
        date = small_outcome(small_forecast(), (None, None, None), False)
        scores = score_day(date)
        self.assertEqual((scores.total, scores.known), (3, 0))
        self.assertIsNone(accuracy([scores], 0, "DATE_EQUAL"))
        self.assertIsNone(accuracy([scores], 0, "PAIR_EQUAL"))
        self.assertIsNone(accuracy([scores], 0, "COMPLETE_DATES"))

    def test_a_common_scenario_cycle_and_its_reversal(self):
        day = small_forecast()
        h, b = model_graph(day, 0), model_graph(day, 1)
        for result in (h, b):
            self.assertEqual((result.triples, result.strict_cycles, result.with_tie, result.strict_transitive), (1, 1, 0, 0))
            self.assertIsNone(result.winner)
            self.assertEqual(result.max_mean, (1, 2, 3))
        assert h.strongest is not None and b.strongest is not None
        self.assertEqual((h.strongest.order, b.strongest.order), ((1, 2, 3), (1, 3, 2)))
        self.assertEqual(h.strongest.wins, (80, 80, 80))
        self.assertEqual(Q(h.strongest.margin, 120), Q(1, 6))

    def test_tied_triple_and_winner_different_from_the_highest_mean(self):
        tie = model_graph(small_forecast((60, 75, 79)), 0)
        self.assertEqual((tie.strict_cycles, tie.with_tie, tie.winner), (0, 1, None))
        winner = model_graph(small_forecast((80, 75, 79), (-1, -2, -1)), 0)
        self.assertEqual((winner.strict_transitive, winner.winner, winner.max_mean), (1, 1, (3,)))

    def test_reject_contradictory_means_and_impossible_edges(self):
        with self.assertRaisesRegex(ValueError, "средних"):
            model_graph(small_forecast(means=(-1, -2, 0)), 0)
        with self.assertRaisesRegex(ValueError, "несовместимы"):
            model_graph(small_forecast((90, 30, 90)), 0)

    def test_probability_comes_from_sixty_joint_rows(self):
        row = dict(h_wins="29", h_ties="2", h_numerator="60", h_mean_gap="0",
                   b_wins="40", b_ties="0", b_numerator="80", b_mean_gap="-1/100")
        key = small_forecast().pairs[0].key
        self.assertEqual(forecast_pair(key, row).directions, (0, 1, 0, -1))
        with self.assertRaisesRegex(InputError, "60 строкам"):
            forecast_pair(key, dict(row, b_numerator="81"))

    def test_two_unknowns_share_one_placement_across_the_cycle(self):
        day = small_outcome(small_forecast(), (Q(0), None, None))
        result = {bound.name: bound for bound in bound_day(day).extrema}
        self.assertEqual((result["H_PROBABILITY"].low, result["H_PROBABILITY"].high), (Q(1, 3), Q(2, 3)))
        gap = result["B_PROBABILITY_MINUS_H_PROBABILITY"]
        self.assertEqual((gap.low, gap.high), (Q(-1, 3), Q(1, 3)))
        self.assertTrue(all(value >= -1 for value in (*gap.low_example, *gap.high_example)))

    def test_no_horizon_does_not_get_a_completed_period(self):
        date = small_outcome(small_forecast(), (None, None, None), False)
        with self.assertRaisesRegex(ValueError, "горизонта"):
            bound_day(date)

    def test_missing_manifest_records_stop(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("run.py").resolve()), temp, str(output)]
            result = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 1)
            saved = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["status"], saved["source"]), ("STOP", str(MANIFEST)))

    def test_forecast_does_not_need_the_outcomes_file(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for path in (MANIFEST, FORECASTS):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, root / path)
            days, _ = load_forecasts(root, load_manifest(root))
            self.assertEqual(len(days), 36)
            self.assertEqual(len(build_graphs(days)), 72)


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest = load_manifest(ROOT)
        cls.forecasts, _ = load_forecasts(ROOT, manifest)
        cls.graphs = build_graphs(cls.forecasts)
        cls.days, _ = load_outcomes(ROOT, manifest, cls.forecasts)
        cls.scores = [score_day(day) for day in cls.days]
        cls.returns = return_days(cls.days)
        cls.bounds = directional_bounds(cls.days)
        cls.deleted = deletions(cls.days, cls.scores)

    def test_coverage_includes_change_date_and_unfinished_horizons(self):
        states = Counter(pair.status for day in self.days for pair in day.pairs)
        self.assertEqual(states, {"CONDITIONAL": 3752, "UNKNOWN": 208, "NO_HORIZON": 360})
        switched = next(day for day in self.days if day.forecast.key[1] == "2021-08-31")
        self.assertTrue(all(pair.actual is not None for pair in switched.pairs))
        self.assertEqual(sum(row.known == row.total for row in self.scores), 21)
        self.assertTrue(all(pair.forecast.directions[2] == 0 for day in self.days for pair in day.pairs))

    def test_main_scores_and_conflict_effect(self):
        self.assertEqual([decimal(accuracy(self.scores, i, "DATE_EQUAL")) for i in range(4)],
                         ["0.500366300", "0.511059774", "0.500000000", "0.515584416"])
        relevant = [row for row in self.returns if row.model == "B" and row.scope == "STRICT_CONFLICT"]
        effect, used = average_return(relevant, "DATE_EQUAL")
        self.assertEqual((sum(row.known for row in relevant), len(used)), (625, 33))
        self.assertEqual(decimal(effect), "-21.730004352")
        upside, _ = average_return(relevant, "DATE_EQUAL", "positive_gain")
        downside, _ = average_return(relevant, "DATE_EQUAL", "negative_gain")
        assert upside is not None and downside is not None
        self.assertEqual(effect, upside + downside)
        self.assertGreater(accuracy(self.scores, 1, "COMPLETE_DATES"), accuracy(self.scores, 3, "COMPLETE_DATES"))

    def test_cycles_and_strict_winners(self):
        h = [row for row in self.graphs if row.model == "H"]
        b = [row for row in self.graphs if row.model == "B"]
        self.assertEqual((sum(row.strict_cycles for row in h), sum(row.strict_cycles for row in b)), (2981, 891))
        self.assertEqual((sum(row.with_tie for row in h), sum(row.with_tie for row in b)), (4799, 5082))
        self.assertFalse(any(row.winner is not None for row in h))
        self.assertEqual(sum(row.winner in row.max_mean for row in b), 11)
        self.assertEqual(max(row.strongest.margin for row in h if row.strongest is not None), 10)
        self.assertEqual(max(row.strongest.margin for row in b if row.strongest is not None), 6)

    def test_deletion_and_exact_shared_missing_bounds(self):
        overall = [row for row in self.deleted if row.year == "ALL"]
        self.assertEqual(len(overall), 93)
        self.assertTrue(all(row.pairs_removed == 15 * row.forecast_dates_removed_from for row in overall))
        self.assertTrue(all(ordering_change(*row.differences[0]) == "SAME" for row in overall))
        self.assertTrue(all(ordering_change(*row.differences[3]) == "SAME" for row in overall))
        self.assertEqual(sum(ordering_change(*row.differences[2]) == "DIFFERENT" for row in overall), 37)
        output = summary(self.days, self.scores, self.returns, self.graphs, self.bounds, self.deleted, {})
        bound = output["proved_direction_bounds"][CONTRASTS[0][0]]
        self.assertEqual((Q(bound["low"]), Q(bound["high"])), (Q(-29, 7920), Q(153, 7920)))

    def test_contract_counts_keys_and_fields(self):
        expected = {"directions": (4320, 6), "daily_scores": (144, 3), "accuracy": (96, 4), "return_by_date": (144, 4),
                    "return_summary": (96, 5), "cycles": (72, 3), "missing_bounds": (264, 3),
                    "missing_summary": (64, 3), "deletions": (1008, 3)}
        for name, fields, records in all_tables(self.days, self.scores, self.returns, self.graphs, self.bounds, self.deleted):
            with self.subTest(name=name):
                rows = list(records)
                count, prefix = expected[name]
                self.assertEqual(len(rows), count)
                self.assertTrue(all(len(row) == len(fields) for row in rows))
                keys = [row[:prefix] for row in rows]
                self.assertEqual(keys, sorted(set(keys)))
                if name == "directions":
                    self.assertEqual(fields[6:12], ("status", "h_probability", "b_probability", "h_mean", "b_mean", "winner"))


if __name__ == "__main__":
    unittest.main()
