import sys
import unittest
from decimal import Decimal as D
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r191 import feed
from r191.results.sol_1.api import distance


def synthetic(navs):
    return [
        {
            "version": "R19", "book": "H", "regime": i, "weight": Fraction(parts, 4),
            "status": "PASS", "nav_usd": D(nav),
        }
        for i, (parts, nav) in enumerate(zip((1, 2, 1), navs))
    ]


class DistanceTest(unittest.TestCase):
    def test_strict_log_boundary_at_worst_capacity(self):
        result = distance(synthetic((25000, 50000, 200000)))
        full_log = result["full_log"]
        self.assertEqual(D(full_log["tv"]), D(".25"))
        self.assertEqual(list(map(D, full_log["weights"])), [0, D(".5"), D(".5")])
        self.assertEqual(D(full_log["after_worst_score"]), 0)
        self.assertEqual(D(full_log["residual"]), 0)
        self.assertIs(full_log["attained"], False)
        self.assertIs(full_log["worst_only_sufficient"], False)
        self.assertIs(full_log["feasible"], True)

        endpoint = result["full_optimum"]
        self.assertEqual(round(D(endpoint["tv"]), 12), D("0.416666666667"))
        self.assertEqual(D(endpoint["weights"][0]), 0)
        self.assertIs(endpoint["attained"], True)

    def test_start_on_open_boundary_and_no_positive_state(self):
        marginal = distance(synthetic((50000, 100000, 150000)))["marginal"]
        self.assertEqual(D(marginal["tv"]), 0)
        self.assertIs(marginal["attained"], False)
        self.assertIs(marginal["feasible"], True)

        result = distance(synthetic((50000, 75000, 100000)))
        for key in ("marginal", "full_log"):
            self.assertIs(result[key]["feasible"], False)
            self.assertIsNone(result[key]["tv"])
        self.assertIs(result["full_optimum"]["attained"], True)
        self.assertEqual(D(result["full_optimum"]["tv"]), D(".75"))

    def test_published_results_use_different_donors(self):
        books = feed.books("R19")
        targets = {
            "H": ("0.296966322381", "0.310425102822", "0.323559169031"),
            "B": ("0.083197775878", "0.089750889067", "0.095281368277"),
        }
        for book, values in targets.items():
            result = distance(books[book])
            for key, expected in zip(("marginal", "full_log", "full_optimum"), values):
                point = result[key]
                self.assertEqual(round(D(point["tv"]), 12), D(expected))
                self.assertEqual(sum(map(D, point["weights"])), 1)
                self.assertIs(point["worst_only_sufficient"], book == "B")
                self.assertIs(point["attained"], key == "full_optimum")
                self.assertEqual(D(point["residual"]), 0)

        unknown = distance(books["M"])
        self.assertEqual(unknown["status"], "UNKNOWN")
        self.assertIsNone(unknown["full_optimum"]["weights"])

    def test_inconsistent_weights_and_version_stop(self):
        rows = synthetic((25000, 50000, 200000))
        rows[1]["weight"] += Fraction(1, 100)
        with self.assertRaisesRegex(ValueError, "^STOP weight$"):
            distance(rows)
        rows[0]["version"] = "R77"
        with self.assertRaisesRegex(ValueError, "^STOP scenario$"):
            distance(rows)


if __name__ == "__main__":
    unittest.main()
