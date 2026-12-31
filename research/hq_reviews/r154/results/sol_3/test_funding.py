"""Авторские проверки без производных архива"""

from copy import deepcopy
from math import fsum
import unittest

from api import EPS, funding, required_proceeds
from run import RATES, Stop, analyze, supported


def example(pct, day, cash=0.0):
    # Вымышленный счет продает только старые бумаги
    # E из десяти равных долей заполняет 80% капитала после комиссии
    fee = 0.001
    sales = 1 - cash
    total = 0.8 * (1 - fee * sales) / (1 + 0.8 * fee)
    caps = (total / 10,) * 10
    budget = min(total, (cash + pct / 100 * (1 - fee) * sales) / (1 + fee))
    h = tuple(min(cap, max(0.0, budget - i * cap)) for i, cap in enumerate(caps))
    u = (budget / len(caps),) * len(caps)
    return {
        "day": day, "end": day + 1, "ready": True,
        "cash": cash, "sales": sales, "a": fee, "b": fee, "hold": (0.0,) * len(caps),
        "caps": caps, "total": total, "budget": budget, "A": 1 - fee * (sales + budget),
        "p": {"H": h, "B": h[::-1], "U": u}, "x": {"U": u},
    }


class FundingTests(unittest.TestCase):
    def test_exact_threshold_and_absent_sales(self):
        row = example(50, 0)
        threshold = required_proceeds(row["cash"], row["total"], row["a"], 1 - row["b"])
        self.assertAlmostEqual(threshold, 0.8 * 1.001 / 1.0008)
        self.assertGreater(threshold, 0.75)
        self.assertLess(threshold, 1)
        self.assertEqual(required_proceeds(1, 0.5, 0.001, 0), 0)
        self.assertIsNone(required_proceeds(0.2, 0.5, 0.001, 0))
        self.assertGreater(required_proceeds(0.2, 0.5, 0.001, 0.1), 1)

    def test_same_shortfall_unique_or_with_choice(self):
        row = example(50, 0)
        row["caps"] = (row["total"],) + (0.0,) * 9
        buys = (row["budget"],) + (0.0,) * 9
        row["p"] = {"H": buys, "B": buys, "U": buys}
        row["x"] = {"U": buys}
        row["actual"] = object()
        row["net"] = object()
        original = example(50, 1)
        self.assertEqual(funding((row,))["choice"], 0)
        self.assertEqual(funding((original,))["choice"], 1)
        ties = deepcopy(original)
        ties["p"]["B"] = ties["p"]["H"]
        statistics = funding((row, original, ties, {"ready": False}))
        self.assertEqual({k: statistics[k] for k in ("full", "limited", "choice", "changed")},
                         {"full": 0, "limited": 3, "choice": 2, "changed": 1})
        expected_eq = row["budget"] / row["A"]
        self.assertAlmostEqual(statistics["equity"], expected_eq)

    def test_strict_volume_and_coordinate_tolerances(self):
        row = example(50, 0)
        row["caps"] = (EPS, EPS, row["total"] - 2 * EPS)
        common = row["budget"] - EPS
        row["p"] = {"H": (EPS, 0.0, common), "B": (0.0, EPS, common)}
        self.assertEqual(funding((row,))["choice"], 0)
        self.assertEqual(funding((row,))["changed"], 0)
        row = example(100, 0)
        row["budget"] = row["total"] - EPS / 2
        self.assertEqual(funding((row,))["full"], 1)
        self.assertEqual(funding(({"ready": False},)),
                         {"full": 0, "limited": 0, "choice": 0, "changed": 0, "equity": None})

    def test_cash_monotone_choice_opens_and_closes(self):
        rows = [example(pct, 0) for pct in RATES]
        self.assertEqual([funding((r,))["changed"] for r in rows], [0, 1, 1, 1, 0])
        self.assertEqual([funding((r,))["full"] for r in rows], [0, 0, 0, 0, 1])
        self.assertTrue(all(fsum(r["p"]["U"]) <= r["budget"] + EPS for r in rows))
        summary = analyze((r,) for r in rows)
        self.assertEqual(summary["active_months"], 1)
        self.assertEqual([level["choice"] for level in summary["levels"]], [0, 1, 1, 1, 0])
        self.assertEqual([t["choice_gained"] for t in summary["transitions"]], [1, 0, 0, 0])
        self.assertEqual([t["choice_lost"] for t in summary["transitions"]], [0, 0, 0, 1])
        self.assertEqual([level["money_status"] for level in summary["levels"]],
                         ["SUPPRESSED"] * 4 + ["IDENTITY"])
        self.assertTrue(all(level["uncovered"] is None for level in summary["levels"][:-1]))
        self.assertEqual(summary["levels"][-1]["uncovered"], 0)

    def test_full_at_an_earlier_level_has_only_structural_values(self):
        summary = analyze((example(pct, 0, cash=0.35),) for pct in RATES)
        self.assertEqual(summary["levels"][3]["full"], 1)
        self.assertEqual(summary["levels"][3]["money_status"], "IDENTITY")
        self.assertEqual(summary["levels"][3]["equity"], 0.8)
        self.assertEqual(summary["levels"][3]["uncovered"], 0.0)

    def test_suppresses_difference_with_only_four_contributors(self):
        n = 6
        zero = (0.0,) * n
        columns = {
            0: ((0.60,) * n, (0.37,) * n, (0.23,) * n),
            25: ((0.60,) * 2 + (0.55,) * 4, (0.25,) * n, (0.35,) * 2 + (0.30,) * 4),
            100: (zero,) * 3,
        }
        self.assertTrue(supported(columns, (0,)))
        self.assertTrue(supported(columns, (25,)))
        self.assertFalse(supported(columns, (0, 25)))

    def test_stops_on_formula_violation(self):
        rows = [example(pct, 0) for pct in RATES]
        rows[2]["budget"] -= 0.02
        with self.assertRaisesRegex(Stop, "денежная формула"):
            analyze((r,) for r in rows)
