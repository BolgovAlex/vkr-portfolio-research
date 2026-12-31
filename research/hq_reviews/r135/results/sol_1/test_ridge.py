import sys
import unittest
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r135 import feed
from r135.results.sol_1 import api, diagnostics as diag, run


def features(a, b=None):
    a = np.asarray(a, dtype=float)
    b = np.zeros(len(a)) if b is None else b
    return np.column_stack((a, b, np.zeros((len(a), 4))))


def block(day, end, x, y):
    return {"day": day, "end": end, "X": x, "y": y}


def two_months():
    return (
        block("2004-01-30", "2004-02-27", features([-0.25, 0.25], [0.25, -0.25]), [-0.25, 0.25]),
        block("2004-02-27", "2004-03-31", features([-0.4, -0.2, 0, 0.2, 0.4], [0, -0.2, 0, 0.4, -0.2]),
              [0.4, -0.2, 0.2, 0.0, -0.4]),
    )


class RidgeTests(unittest.TestCase):
    def test_matches_independent_augmented_least_squares(self):
        train = two_months()
        model = api.fit(train, "2004-04-30")
        matrices = []
        targets = []
        for month in train:
            y = np.asarray(month["y"])
            design = np.column_stack((np.ones(len(y)), month["X"]))
            matrices.append(design / np.sqrt(len(y)))
            targets.append(y / np.sqrt(len(y)))
        penalty = np.column_stack((np.zeros(api.FEATURES), np.eye(api.FEATURES)))
        expected = np.linalg.lstsq(
            np.vstack((*matrices, penalty)), np.concatenate((*targets, np.zeros(api.FEATURES))), rcond=None,
        )[0]
        np.testing.assert_allclose(np.r_[model.intercept, model.slope], expected, atol=1e-14)
        self.assertEqual((model.months, model.observations), (2, 7))

    def test_duplicate_rows_of_same_month_do_not_raise_month_weight(self):
        a, b = two_months()
        longer = {**b, "X": np.tile(b["X"], (5, 1)), "y": np.tile(b["y"], 5)}
        initial = api.fit((a, b), "2004-04-30")
        replicated = api.fit((a, longer), "2004-04-30")
        np.testing.assert_allclose(initial.slope, replicated.slope, atol=1e-14)
        self.assertAlmostEqual(initial.intercept, replicated.intercept, places=14)

    def test_one_mature_month_and_literal_maturity_cutoff(self):
        a, _ = two_months()
        s = {"day": "2004-03-31", "rank_ok": True, "train": (a,), "features": features([-0.2, 0.2])}
        prediction = api.predict(s)["ridge"]
        self.assertGreater(prediction[1], prediction[0])
        self.assertEqual(api.estimate(s)[1].months, 1)
        with self.assertRaisesRegex(api.Invalid, "IMMATURE_OR_UNORDERED_TRAIN"):
            api.predict({**s, "day": a["end"]})
        self.assertEqual(api.predict({"rank_ok": False}), {})

    def test_constant_columns_and_constant_target(self):
        x = np.full((3, api.FEATURES), 0.17)
        train = (block("2004-01-30", "2004-02-27", x, [0.23] * 3),)
        s = {"day": "2004-03-31", "rank_ok": True, "train": train, "features": features([-0.2, 0.2])}
        values, model = api.estimate(s)
        np.testing.assert_array_equal(values["ridge"], [0.23, 0.23])
        np.testing.assert_array_equal(model.slope, np.zeros(api.FEATURES))

    def test_irrelevant_fields_cannot_affect_signal(self):
        s = {"day": "2004-04-30", "rank_ok": True, "train": two_months(),
             "features": features([0.1, 0.2, 0.3])}
        additions = {"order": {"x": (999,)}, "actual": (None, 5), "next_ready": False, "lost": (1, 1, 1)}
        expected = api.predict(s)["ridge"]
        np.testing.assert_array_equal(api.predict({**s, **additions})["ridge"], expected)
        np.testing.assert_array_equal(api.estimate(s)[0]["ridge"], expected)


class RankChecks(unittest.TestCase):
    def test_tied_spearman_uses_average_ranks_and_exact_tie_signs(self):
        actual = [2, 4, 4, 5, 1]
        scores = {
            "ridge": [0.1, 0.2, 0.2, 0.5, 0.12], "historical": [1, 2, 2, 5, 1.2],
            "reversal": [0.4, 0.3, 0.3, 0.2, 0.5], "boost": [0.3, 0.2, 0.2, 0.5, 0.12],
        }
        fit = diag.rankings(scores, actual)
        for label, (value, _) in fit["metrics"].items():
            self.assertAlmostEqual(value.value(), spearmanr(scores[label], actual).statistic, places=14)
        self.assertEqual(diag.differences(fit["metrics"], "historical")["rho_direction"], 0)
        self.assertEqual(diag.differences(fit["metrics"], "reversal")["rho_direction"], 1)

    def test_partial_outcomes_and_constant_score_have_distinct_masks(self):
        scores = {name: [1, 2, 3] for name in diag.METHODS}
        scores["historical"] = [1, 1, 1]
        partial = diag.rankings(scores, [0.05, None, -0.02])
        self.assertEqual((partial["support"], partial["missing_assets"], partial["metrics"]), ("INCOMPLETE", 1, {}))
        self.assertTrue(partial["constants"]["historical"])
        complete = diag.rankings(scores, [0.05, 0.03, -0.02])
        self.assertIsNone(diag.differences(complete["metrics"], "historical"))
        self.assertIsNotNone(diag.differences(complete["metrics"], "reversal"))
        self.assertEqual(diag.rankings(scores, [0.05] * 3)["support"], "CONSTANT_ACTUAL")

    def test_top_quarter_divides_places_at_the_tie(self):
        scores = np.array([4.0, 3.0, 3.0, 2.0, 2.0])
        prices = np.array([0.6, 0.4, 0.0, 0.1, 0.1])
        self.assertAlmostEqual(diag.top_quarter(scores, prices), 0.16, places=14)
        flipped = [0, 2, 1, 3, 4]
        self.assertEqual(diag.top_quarter(scores, prices), diag.top_quarter(scores[flipped], prices[flipped]))


def order(x, c, fee=0.0):
    return {"x": x, "c": c, "fee": fee, "e": 0.04, "turnover": 0.04 + sum(abs(a - b) for a, b in zip(x, c))}


def move_row(saved, scores):
    move = feed.propose(saved, scores)
    return {
        "ready": True, "rank_ok": True, "order": saved, "scores": {"ridge": scores},
        "moves": {"ridge": move}, "weights": {"ridge": feed.allocation(saved, move)},
    }


class TransferChecks(unittest.TestCase):
    def test_receiver_cap_and_eligible_pair_priority(self):
        row = move_row(order((0.02, 0.1, 0.098, 0.03), (0.01, 0.1, 0.098, 0.04)), [0, 5, 3, 4])
        checked = diag.transfer(row)
        self.assertEqual(row["moves"]["ridge"][:2], (0, 2))
        self.assertEqual(checked["constraints"], ("RECIPIENT_CAP",))
        self.assertAlmostEqual(checked["d"], 0.002)
        self.assertLessEqual(max(checked["stock_error"], checked["turnover_error"]), feed.TOL)

    def test_tie_break_and_joint_limits(self):
        saved = order((0.01, 0.03, 0.04), (0.0, 0.01, 0.04))
        row = move_row(saved, [0, 0, 1])
        checked = diag.transfer(row)
        self.assertEqual(row["moves"]["ridge"], (0, 2, 0.01))
        self.assertEqual(checked["best_gap_ties"], 1)
        self.assertEqual(checked["constraints"], ("DONOR_PURCHASE", "ONE_PERCENT"))

    def test_tiny_positive_and_no_move_statuses(self):
        saved = order((1e-12, 0.03), (0.0, 0.03))
        checked = diag.transfer(move_row(saved, [-1, 0]))
        self.assertEqual(checked["d"], 1e-12)
        self.assertEqual(checked["constraints"], ("DONOR_PURCHASE",))
        self.assertEqual(diag.transfer(move_row(saved, [1, 1]))["status"], "CONSTANT_SCORE")
        self.assertEqual(diag.transfer(move_row(saved, [1, 0]))["status"], "NO_POSITIVE_GAP")
        self.assertEqual(diag.transfer(move_row(order((0.03, 0.04), (0.03, 0.04)), [0, 1]))["status"], "NO_FEASIBLE_PAIR")
        self.assertEqual(diag.transfer({"ready": False})["status"], "NOT_READY")
        self.assertEqual(diag.transfer({"ready": True, "rank_ok": False})["status"], "WARMUP")


class Tape:
    DAYS = ("2004-04-30", "2004-05-31")

    def __init__(self, last_answer):
        self.last_answer = last_answer
        self.trace = []

    def walk(self, root, predict, *, through):
        end_dates = (*self.DAYS[1:], "2004-06-30")
        for day, end in zip(self.DAYS, end_dates, strict=True):
            self.trace.append(("signal", day))
            score = predict({"day": day, "rank_ok": True, "train": two_months(), "features": features([-0.2, 0, 0.2])})
            saved = order((0.02, 0.04, 0.06), (0.01, 0.04, 0.06))
            row = move_row(saved, score["ridge"])
            row["scores"].update({label: [-0.1, 0.1, 0.0] for label in diag.CONTROLS})
            self.trace.append(("answer", end))
            actual = (0.0, 0.1, None) if not self.last_answer and day == self.DAYS[-1] else (0.0, 0.1, 0.2)
            yield {**row, "day": day, "end": end, "link_ok": True, "actual": actual}
            if day == through:
                break


class SequentialChecks(unittest.TestCase):
    def test_remove_later_answer_keeps_past_and_current_transfer(self):
        a, b = Tape(True), Tape(False)
        full, errors, count = run.study(Path("."), source=a)
        cut, other_errors, other_count = run.study(Path("."), source=b)
        self.assertEqual((errors, other_errors, count, other_count), ([], [], 2, 2))
        self.assertEqual(full[0]["rank"], cut[0]["rank"])
        self.assertEqual(full[1]["transfer"], cut[1]["transfer"])
        np.testing.assert_array_equal(full[1]["model"].slope, cut[1]["model"].slope)
        self.assertEqual(cut[1]["rank"]["support"], "INCOMPLETE")
        self.assertEqual(a.trace, b.trace)


if __name__ == "__main__":
    unittest.main()
