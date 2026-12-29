from collections import Counter
import json
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from replay import AFTER_CLOSE, SCORE_DEN, Evaluator, Refusal, aggregate, pair_score
from run import AUTHOR_TESTS, probes, summarize
from study import OUTCOME_PATH, OutcomeArchive, load_forecast_plan, replay, run_full


ROOT = Path(__file__).resolve().parents[5]


class StudyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plans, cls.forecasts = load_forecast_plan(ROOT)
        cls.result = run_full(ROOT)
        cls.summary = summarize(cls.result)
        cls.raw = (ROOT / OUTCOME_PATH).read_bytes()
        lines = cls.raw.splitlines(keepends=True)
        cls.offsets = {"2019": 0}
        for index, year in enumerate(("2020", "2021"), 1):
            cls.offsets[year] = sum(map(len, lines[:1 + index * 1440]))

    def before_first_exit(self, year):
        plan = self.plans[year]
        evaluator = Evaluator(plan)
        archive = OutcomeArchive(ROOT / OUTCOME_PATH, self.offsets[year])
        due = plan.periods[0].exit
        through = plan.trading[plan.trading.index(due) - 1]
        rows = list(replay(evaluator, self.forecasts, archive, through))
        return evaluator, archive, rows, due

    def test_schedule_and_last_empty_horizon(self):
        for year, plan in self.plans.items():
            with self.subTest(year=year):
                self.assertEqual(len(plan.trading), 253)
                self.assertEqual(len(plan.periods), 12)
                for period, follower in zip(plan.periods[:-2], plan.periods[1:-1]):
                    self.assertEqual(period.exit, follower.entry)
                    self.assertGreater(period.exit, follower.signal)
                self.assertEqual(plan.periods[-1].entry, "")
                self.assertEqual(plan.periods[-1].exit, "")
        self.assertEqual(self.plans["2020"].trading[-1], "2020-12-30")
        self.assertEqual(len(self.result["last_signals"]), 3)
        self.assertTrue(all(row["status"] == "NO_HORIZON" and row["available_after"] == ""
                            and row["no_horizon"] == 120 for row in self.result["last_signals"]))

    def test_reject_early_phase_without_reading_due_result(self):
        for year in self.plans:
            with self.subTest(year=year):
                evaluator, archive, history, due = self.before_first_exit(year)
                snapshot = evaluator.snapshot()
                self.assertEqual(history[-1]["evaluated_pairs"], 0)
                self.assertEqual(history[-1]["pending_pairs"], 240)
                self.assertEqual(archive.offset, self.offsets[year])

                def forbidden(*key):
                    raise AssertionError(f"Доступ до закрытия {key}")

                with self.assertRaises(Refusal) as error:
                    evaluator.advance(due, "BEFORE_CLOSE", forbidden, forbidden)
                self.assertEqual(error.exception.status, "STOP")
                self.assertEqual(snapshot, evaluator.snapshot())
                accepted = evaluator.advance(due, AFTER_CLOSE, forbidden, archive.take)
                self.assertEqual((accepted["evaluated_pairs"], accepted["pending_pairs"]), (120, 120))

    def test_unavailable_outcome_file_is_never_opened_in_early_prefix(self):
        for year, plan in self.plans.items():
            with self.subTest(year=year), tempfile.TemporaryDirectory() as tmp:
                expected_eval, _, expected, due = self.before_first_exit(year)
                through = plan.trading[plan.trading.index(due) - 1]
                absent = Path(tmp) / "missing.csv"
                stream = OutcomeArchive(absent)
                evaluator = Evaluator(plan)
                rows = list(replay(evaluator, self.forecasts, stream, through))
                self.assertEqual(rows, expected)
                self.assertEqual(evaluator.snapshot(), expected_eval.snapshot())
                self.assertEqual(stream.offset, 0)
                with self.assertRaises(Refusal) as error:
                    next(replay(evaluator, self.forecasts, stream, due))
                self.assertEqual(error.exception.status, "UNKNOWN")

    def test_cut_and_changed_future_outcome_leave_all_three_prefixes_equal(self):
        for year, plan in self.plans.items():
            with self.subTest(year=year), tempfile.TemporaryDirectory() as tmp:
                checkpoint = self.result["checkpoints"][year]
                limit, offset = checkpoint["day"], checkpoint["outcome_offset"]
                good = Evaluator(plan)
                full_prefix = list(replay(good, self.forecasts, OutcomeArchive(ROOT / OUTCOME_PATH, self.offsets[year]), limit))
                self.assertEqual(good.snapshot(), checkpoint["state"])
                old = {key: value for key, value in self.forecasts.items() if key[0] == year and key[1] <= limit}
                cut = Path(tmp) / "cut.csv"
                cut.write_bytes(self.raw[:offset])
                first, rest = self.raw[offset:].split(b"\n", 1)
                pieces = first.split(b",")
                pieces[9] = b"invalid_future_return"
                tampered = Path(tmp) / "changed.csv"
                tampered.write_bytes(self.raw[:offset] + b",".join(pieces) + b"\n" + rest)
                for alternative in (cut, tampered):
                    changed = Evaluator(plan)
                    cursor = OutcomeArchive(alternative, self.offsets[year])
                    prefix = list(replay(changed, old, cursor, limit))
                    self.assertEqual(prefix, full_prefix)
                    self.assertEqual(changed.snapshot(), good.snapshot())
                    self.assertEqual(cursor.offset, offset)
                    first_due = min(p.exit for p in plan.periods if p.exit and p.exit > limit)
                    with self.assertRaises(Refusal) as error:
                        list(replay(changed, old, cursor, first_due))
                    self.assertEqual(error.exception.status, "STOP")
                    self.assertEqual(cursor.offset, offset)

    def test_checkpoint_roundtrip_continues_exactly(self):
        uninterrupted = run_full(ROOT, checkpoint=False)
        for key in ("timeline", "daily", "date_scores", "last_signals", "timing", "gaps", "metrics"):
            self.assertEqual(self.result[key], uninterrupted[key])
        for year, saved in self.result["checkpoints"].items():
            round_trip = json.loads(json.dumps(saved["state"]))
            restored = Evaluator.restore(self.plans[year], round_trip)
            self.assertEqual(restored.snapshot(), saved["state"])
            self.assertEqual(len(restored.pending), 2)
            self.assertGreater(len(restored.scores), 0)

    def test_cannot_restore_another_year_or_inconsistent_boundary(self):
        saved = self.result["checkpoints"]["2019"]["state"]
        with self.assertRaises(Refusal):
            Evaluator.restore(self.plans["2020"], saved)
        with self.assertRaises(Refusal):
            Evaluator.restore(self.plans["2019"], dict(saved, pending={}))
        with self.assertRaises(Refusal):
            Evaluator.restore(self.plans["2019"], dict(saved, closed=0))

    def test_duplicate_signal_and_foreign_forecast_do_not_change_state(self):
        evaluator = Evaluator(self.plans["2020"])
        day = evaluator.plan.trading[0]
        foreign = self.forecasts["2019", self.plans["2019"].periods[-1].signal]

        def forbidden(*key):
            raise AssertionError(f"Исход запрошен раньше срока {key}")

        with self.assertRaises(Refusal):
            evaluator.advance(day, AFTER_CLOSE, lambda *_: foreign, forbidden)
        self.assertEqual(evaluator.closed, 0)
        evaluator.advance(day, AFTER_CLOSE, lambda *key: self.forecasts[key], forbidden)
        state = evaluator.snapshot()
        with self.assertRaises(Refusal):
            evaluator.advance(day, AFTER_CLOSE, forbidden, forbidden)
        self.assertEqual(evaluator.snapshot(), state)

    def test_missing_duplicate_or_foreign_outcome_is_atomic(self):
        evaluator, archive, _, due = self.before_first_exit("2019")
        before = evaluator.snapshot()
        first = evaluator.plan.periods[0]
        rows = archive.take("2019", first.signal)
        options = (
            rows[1:],
            [rows[0], rows[0], *rows[2:]],
            [dict(rows[0], year="2020"), *rows[1:]],
            [dict(rows[0], exit="2019-01-31"), *rows[1:]],
            [{key: value for key, value in rows[0].items() if key != "y_i"}, *rows[1:]],
        )
        for options_rows in options:
            with self.assertRaises(Refusal) as bad:
                evaluator.advance(due, AFTER_CLOSE, lambda *key: self.forecasts[key], lambda *_: options_rows)
            self.assertEqual(bad.exception.status, "STOP")
            self.assertEqual(evaluator.snapshot(), before)

    def test_tie_is_average_of_two_binary_losses(self):
        self.assertEqual(pair_score(90, "I"), (1800, 2))
        self.assertEqual(pair_score(90, "J"), (16200, 0))
        loss, direction = pair_score(90, "TIE")
        self.assertEqual((Fraction(loss, SCORE_DEN), direction), (Fraction("0.3125"), 1))
        self.assertEqual(pair_score(60, "I"), (7200, 1))

    def test_no_evaluated_pairs_does_not_create_zero_score(self):
        summary = aggregate([dict(known=0, unknown=120, h_square=0, b_square=0, h_correct=0, b_correct=0)])
        self.assertEqual((summary["evaluated_dates"], summary["unknown"]), (0, 120))
        self.assertIsNone(summary["h_brier"])
        self.assertIsNone(summary["delta"])
        self.assertIsNone(summary["b_direction"])

    def test_published_denominators_and_equal_date_delta(self):
        self.assertEqual((self.summary["forecasts"], self.summary["known"],
                          self.summary["unknown"], self.summary["no_horizon"]), (4320, 3752, 208, 360))
        self.assertEqual((self.summary["complete_horizon_dates"], self.summary["daily_closes"]), (33, 759))
        self.assertEqual(self.result["metrics"]["ALL"]["full_dates"], 21)
        total = sum(row["delta"] for row in self.result["date_scores"]) / 33
        self.assertEqual(self.result["metrics"]["ALL"]["delta"], total)
        self.assertEqual(format(total, ".12f"), "0.002682500370")
        removed = self.result["metrics"]["ALL_WITHOUT_2021_08_31"]
        self.assertEqual((removed["known"], removed["closed_dates"]), (3632, 32))

    def test_timing_causes_two_sign_changes_and_three_missing_first_scores(self):
        statuses = Counter(row["status"] for row in self.result["timing"])
        self.assertEqual(statuses, {"STRICT_FLIP": 2, "FIRST_EVALUATION_EARLY": 3,
                                    "NO_EVALUATION": 3, "UNCHANGED": 28})
        changes = [(row["signal"], row["actual_sign"], row["early_sign"], row["earliest_after"])
                   for row in self.summary["strict_sign_changes"]]
        self.assertEqual(changes, [("2021-06-30", "H", "B", "2021-07-01"),
                                   ("2021-07-30", "B", "H", "2021-08-02")])
        self.assertEqual(self.summary["affected_signals"], 5)

    def test_daily_counts_conserve_and_unknown_keeps_known_side(self):
        for row in self.result["daily"]:
            self.assertEqual(row["issued_pairs"], row["pending_pairs"] + row["evaluated_pairs"]
                             + row["resolved_unknown"] + row["no_horizon"])
        self.assertEqual(Counter(row["status"] for row in self.result["gaps"]), {"UNKNOWN": 208, "NO_HORIZON": 360})
        one = next(row for row in self.result["gaps"] if row["reason"] == "I_UNKNOWN")
        self.assertEqual(one["y_i"], "")
        self.assertTrue(one["y_j"])
        self.assertGreater(one["available_after"], one["signal"])

    def test_reported_refusal_probes_are_all_stop(self):
        rows = probes(self.plans, self.forecasts)
        self.assertEqual(Counter(row["status"] for row in rows), {"STOP": 18})
        self.assertTrue(all((row["closed_after"] > 0) == (row["probe"] == "BEFORE_DUE_CLOSE") for row in rows))
        self.assertEqual(len(unittest.defaultTestLoader.getTestCaseNames(type(self))), AUTHOR_TESTS)


if __name__ == "__main__":
    unittest.main()
