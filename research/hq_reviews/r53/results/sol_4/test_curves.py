import sys
import unittest
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r53.results.sol_4.curves import COST_PER_SHARE_CENT, analyze_curves

C = COST_PER_SHARE_CENT


def purchase(model, security_id, shares, gap, net, entry=100):
    return {
        "model": model,
        "security_id": security_id,
        "symbol": security_id,
        "shares": shares,
        "entry_cents": entry,
        "limit_cents": entry + gap,
        "fee_micro": 3 * shares * entry,
        "observed_net_micro": net,
    }


def rows(tables, file, **where):
    return [row for row in tables[file][1] if all(row.get(key) == value for key, value in where.items())]


class CurvesTest(unittest.TestCase):
    def test_integer_curves_and_cash_at_each_cap(self):
        tables = analyze_curves([purchase("H", "A", 2, 1, 3 * C), purchase("H", "B", 3, 3, 4 * C)])
        curve = rows(tables, "cost.csv", model="H")
        self.assertEqual([row["step_cents"] for row in curve], [0, 1, 2, 3])
        self.assertEqual([row["extra_micro"] for row in curve], [0, 5 * C, 8 * C, 11 * C])
        self.assertEqual([row["net_micro"] for row in curve], [7 * C, 2 * C, -C, -4 * C])
        cash = 100_000_000_000 - 5 * 100 * C
        self.assertEqual([row["remaining_cash_micro"] for row in curve], [cash - row["extra_micro"] for row in curve])
        crossing, = rows(tables, "crossings.csv", target="H")
        self.assertEqual((crossing["zero_kind"], crossing["start_cents"], crossing["end_cents"]), ("CROSS", "5/3", "5/3"))
        self.assertEqual((crossing["integer_before_net_micro"], crossing["integer_after_net_micro"]), (2 * C, -C))

    def test_pair_can_cross_more_than_once(self):
        tables = analyze_curves([purchase("B", "A", 3, 2, C), purchase("H", "A", 2, 5, 0)])
        curve = rows(tables, "pair_cost.csv", pair="B-H")
        self.assertEqual([row["net_micro"] for row in curve], [C, 0, -C, C, 3 * C, 5 * C])
        crossings = rows(tables, "crossings.csv", target="B-H")
        self.assertEqual([r["start_cents"] for r in crossings], ["1/1", "5/2"])
        self.assertEqual([(r["sign_before"], r["sign_after"]) for r in crossings], [(1, -1), (-1, 1)])

    def test_piecewise_tangency_and_end_at_zero(self):
        tables = analyze_curves([purchase("B", "A", 3, 2, 2 * C), purchase("H", "A", 2, 5, 0)])
        touching, = rows(tables, "crossings.csv", target="B-H")
        self.assertEqual((touching["zero_kind"], touching["start_cents"]), ("TOUCH", "2/1"))
        self.assertEqual((touching["sign_before"], touching["sign_after"]), (1, 1))

        tables = analyze_curves([purchase("H", "A", 2, 3, 6 * C)])
        endpoint, = rows(tables, "crossings.csv", target="H")
        self.assertEqual((endpoint["zero_kind"], endpoint["start_cents"], endpoint["sign_after"]), ("BOUNDARY", "3/1", ""))

    def test_zero_plateau_and_zero_domain(self):
        tables = analyze_curves([
            purchase("B", "A", 1, 1, C),
            purchase("B", "B", 1, 4, 0),
            purchase("H", "C", 1, 2, 0),
        ])
        plateau, = rows(tables, "crossings.csv", target="B-H")
        self.assertEqual((plateau["zero_kind"], plateau["start_cents"], plateau["end_cents"]), ("ZERO_INTERVAL", "1/1", "2/1"))
        self.assertEqual((plateau["sign_before"], plateau["sign_after"]), (1, -1))

        tables = analyze_curves([])
        point, = rows(tables, "crossings.csv", target="H")
        self.assertEqual((point["zero_kind"], point["start_cents"], point["end_cents"]), ("BOUNDARY", "0/1", "0/1"))

    def test_independent_shared_witnesses_attain_integer_extremes(self):
        tables = analyze_curves([
            purchase("B", "A", 3, 2, C),
            purchase("H", "A", 2, 5, 0),
            purchase("B", "B", 1, 3, 0),
            purchase("H", "C", 2, 1, 0),
        ])
        bounds, = rows(tables, "independent_bounds.csv", pair="B-H")
        issues = rows(tables, "pair_issue_bounds.csv", pair="B-H")

        def net(a, b, c):
            return C * (1 - 3 * min(a, 2) + 2 * min(a, 5) - min(b, 3) + 2 * min(c, 1))

        reachable = [net(*steps) for steps in product(range(6), range(4), range(2))]
        self.assertEqual((bounds["lower_net_micro"], bounds["upper_net_micro"]), (min(reachable), max(reachable)))
        for edge in ("lower", "upper"):
            steps = {issue["security_id"]: issue[f"{edge}_step_cents"] for issue in issues}
            self.assertEqual(bounds[f"{edge}_net_micro"], net(*(steps[key] for key in ("A", "B", "C"))))
        self.assertEqual(bounds["common_shares"], 2)
        self.assertEqual(bounds["common_cancelled_cost_cap_micro"], 4 * C)
        self.assertEqual([r["security_id"] for r in issues], ["A", "B", "C"])


if __name__ == "__main__":
    unittest.main()
