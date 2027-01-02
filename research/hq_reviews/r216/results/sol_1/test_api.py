"""Авторские проверки радиусов, свидетелей и границ календаря"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r216 import feed
from r216.results.sol_1.api import frontier, study


def _snapshot(b_nav, b_count, m_nav, m_count):
    books = {}
    for key, nav, count in (("B", b_nav, b_count), ("M", m_nav, m_count), ("H", 12, 0)):
        equity = 5 * count
        books[key] = dict(
            nav=nav, equity=equity, cash=nav - equity, pending=0, rights=0,
            shares={"x": count} if count else {},
        )
    return dict(id="2020-05-01", phase="MODEL", books=books, prices={"x": 5})


def _order(snapshot):
    return frontier(snapshot)["pairs"]["B-M"]["targets"]["ORDER"]


class TestFrontier(unittest.TestCase):
    def test_exact_final_radii_and_witnesses(self):
        c = feed.cases()[-1]
        result = frontier(c)
        b_m = result["pairs"]["B-M"]["targets"]
        order = b_m["ORDER"]
        self.assertEqual(Q(order["rho_bp"]), Q(10_000 * 4_088_865_711, 95_933_860_000))
        self.assertEqual(Q(order["gap_usd"]), Q("4088.865711"))
        self.assertLess(Q(order["independent_bp"]), Q(order["rho_bp"]))
        self.assertEqual(b_m["YEAR"]["stress"]["100"]["common"]["sign"], "POSITIVE")
        self.assertEqual(b_m["YEAR"]["stress"]["100"]["independent"]["sign"], "BOTH_SIGNS")
        for pair, entry in result["pairs"].items():
            for row in entry["targets"].values():
                q = Q(row["q"])
                gap, terms = feed.linear(c, pair, q)
                moves = {i: Q(v) for i, v in row["shifts_bp"].items()}
                end = gap + sum(terms[i] * d / 10_000 for i, d in moves.items())
                self.assertEqual(end, 0)
                self.assertEqual(max(map(abs, moves.values())), Q(row["rho_bp"]))

                separate = row["independent_shifts_bp"]
                a, b = pair.split("-")
                marks_left = sum(
                    Q(d) * c["books"][a]["shares"][i] * c["prices"][i] / 10_000
                    for i, d in separate["left"].items()
                )
                marks_right = sum(
                    Q(d) * c["books"][b]["shares"][i] * c["prices"][i] / 10_000
                    for i, d in separate["right"].items()
                )
                self.assertEqual(gap + marks_left - q * marks_right, 0)
                bound = max(abs(Q(d)) for group in separate.values() for d in group.values())
                self.assertEqual(bound, Q(row["independent_bp"]))

    def test_compensation_exact_touch_and_price_bound(self):
        compensation = _order(_snapshot(16, 2, 12, 2))
        self.assertEqual(compensation["status"], "NONE")
        self.assertEqual(compensation["norm_usd"], "0")
        self.assertIsNone(compensation["rho_bp"])
        self.assertEqual(compensation["independent_bp"], "2000")

        tie = _order(_snapshot(12, 2, 12, 2))
        self.assertEqual(tie["rho_bp"], "0")
        self.assertEqual(tie["stress"]["100"]["common"]["sign"], "TIE")

        edge = _order(_snapshot(101, 20, 100, 0))
        self.assertEqual(edge["rho_bp"], "100")
        self.assertEqual(edge["stress"]["100"]["common"]["sign"], "NONNEGATIVE")
        self.assertEqual(_order(_snapshot(101, 20, 1, 0))["rho_bp"], "10000")
        outside = _order(_snapshot(101, 20, 202, 0))
        self.assertEqual(outside["status"], "NONE")
        self.assertEqual(outside["reason"], "NONNEGATIVE_PRICE_BOUND")

    def test_persistent_lead_on_checked_dates(self):
        evidence = study()["summary"]["leadership_at_1pct"]
        self.assertEqual(evidence["all"]["common"]["first_date"], "2020-10-30")
        self.assertEqual(evidence["all"]["independent"]["first_date"], "2020-11-30")
        self.assertEqual(evidence["MODEL"]["common"]["first_date"], "2020-02-28")
        self.assertEqual(evidence["MODEL"]["common"]["guaranteed"], 5)
        self.assertEqual(evidence["PLAN_CLOSE_3"]["common"]["guaranteed"], 3)
        self.assertEqual(evidence["PLAN_CLOSE_3"]["independent"]["guaranteed"], 2)


if __name__ == "__main__":
    unittest.main()
