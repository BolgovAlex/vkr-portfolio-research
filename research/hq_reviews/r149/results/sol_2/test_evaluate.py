from fractions import Fraction as Q
from math import fsum, log
import unittest

import numpy as np

from api import evaluate
from bootstrap import block_indices, bounds
from release import Release
from run import _points, measure


def plan(values, cost):
    q = tuple(map(Q, values))
    cost = Q(cost)
    stock = sum(q)
    return dict(q=q, stock=stock, cost=cost, cash=1 - cost - stock)


def row():
    j = plan(("0.05", "0.05"), "0.001")
    k = plan(("0.03", "0.05"), "0.0008")
    w = plan(("0.05", "0.02"), "0.0007")
    return dict(plans={0: dict(best=j, simple=k, ray=w, clip=j, winner="ray"), 50: None},
                clip=None, ray=None, r=(0.1, -0.2), ready=True, day="2000-01-03", end="2000-02-01")


def shared_growth(point, tape):
    return fsum((float(1 - point["cost"]),
                 *(float(q) * r for q, r in zip(point["q"], tape["r"], strict=True))))


class TestEvaluate(unittest.TestCase):
    def test_api_uses_selected_control_only(self):
        factors = evaluate(row())
        self.assertEqual(set(factors), {"J", "K", "W"})
        self.assertAlmostEqual(factors["J"], 0.994)
        self.assertAlmostEqual(factors["K"], 0.9922)
        self.assertAlmostEqual(factors["W"], 1.0003)

    def test_observed_gap_decomposes_for_both_metrics(self):
        result = measure(row(), shared_growth)
        pairs = result["pairs"]
        self.assertAlmostEqual(pairs["J-K"]["log_bp"], log(0.994 / 0.9922))
        self.assertAlmostEqual(float(pairs["J-K"]["downside_bp"]), -0.0018)
        for key in ("log_bp", "downside_bp"):
            self.assertAlmostEqual(float(pairs["J-W"][key]),
                                   float(pairs["J-K"][key] + pairs["K-W"][key]))
        self.assertEqual(result["signs"], {"J-K": 1, "K-W": -1, "J-W": -1})

    def test_stop_never_loads_outcome_and_unknown_is_an_error(self):
        self.assertIsNone(evaluate({"plans": {0: None}}))
        case = row()
        case.pop("r")
        with self.assertRaisesRegex(ValueError, "Закрытие еще недоступно"):
            evaluate(case)

    def test_equal_factors_and_equal_plans_are_distinct(self):
        case = row()
        case["r"] = (0.0, 0.0)
        case["plans"][0]["simple"] = plan(("0.03", "0.05"), "0.001")
        result = measure(case, shared_growth)
        self.assertEqual(result["signs"]["J-K"], 0)
        self.assertFalse(result["same_jk"])


class TestBootstrap(unittest.TestCase):
    def test_indices_are_circular_truncated_and_common(self):
        first = block_indices(7, 3, draws=15)
        second = block_indices(7, 3, draws=15)
        np.testing.assert_array_equal(first, second)
        self.assertEqual(first.shape, (15, 7))
        for start in (0, 3):
            np.testing.assert_array_equal((first[:, start:start + 2] + 1) % 7, first[:, start + 1:start + 3])

    def test_many_draws_of_one_month_do_not_support_interval(self):
        values = np.array([0.04, 0.0, 0.0, 0.0, 0.0, 0.0])
        indices = np.array([[0] * 6, [1] * 6])
        interval, evidence = bounds(values[indices].mean(axis=1), indices, values)
        self.assertAlmostEqual(interval[0], 0.001)
        self.assertAlmostEqual(interval[1], 0.039)
        release = Release(6, [], [], range(6))
        self.assertFalse(release.allow(evidence[0], origin=values))
        self.assertFalse(release.allow(evidence[1], origin=values))


class TestRelease(unittest.TestCase):
    def test_known_total_cannot_reveal_sparse_second_term(self):
        total = np.linspace(0.001, 0.002, 80)
        residual = np.zeros(80)
        residual[[0, 8, 11, 19]] = 0.0001
        data = {
            ("H", label, metric): value
            for label, value in (("J-K", residual), ("K-W", total - residual), ("J-W", total))
            for metric in ("log_bp", "downside_bp")
        }
        release = Release(80, [], [total], range(80))
        use = [dict(pairs={}, signs=dict.fromkeys(("J-K", "K-W", "J-W"), 1), same_jk=False) for _ in total]
        result, _ = _points({"H": use}, data, release)
        self.assertIsNotNone(result["H"]["pairs"]["J-W"]["means"]["log_bp"])
        self.assertIsNone(result["H"]["pairs"]["J-K"]["means"]["log_bp"])
        self.assertIsNone(result["H"]["pairs"]["K-W"]["means"]["log_bp"])
