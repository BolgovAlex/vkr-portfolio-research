import sys
import unittest
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import account
from r192 import feed


def example():
    b = {
        (0, "series_0"): ("0.275", "1.25"),
        (1, "published"): ("0.25", "1.5"),
        (2, "series_1"): ("0.35", "1.5"),
    }
    cells = []
    for regime, access in feed.KEYS:
        draw, turn = b.get((regime, access), ("0.20", "1"))
        changes = {"drawdown": Decimal(draw), "turnover": Decimal(turn)}
        cells.append({
            "regime": regime,
            "access": access,
            "H": {"drawdown": Decimal("0.20"), "turnover": Decimal(1)},
            "B": changes,
            "K": changes.copy(),
        })
    vertices = [
        tuple(Fraction(count, 36) for count in law)
        for law in (
            (0, 4, 0, 0, 0, 16, 0, 0, 0, 0, 2, 5, 9, 0, 0),
            (4, 0, 0, 0, 0, 14, 0, 2, 0, 0, 0, 9, 7, 0, 0),
        )
    ]
    return cells, vertices, feed.benchmarks()


class AccountTests(unittest.TestCase):
    def test_exact_paired_means_and_canonical_ties(self):
        inputs = example()
        before = deepcopy(inputs)
        result = account(*inputs)
        self.assertEqual(inputs, before)
        self.assertEqual(result["status"], "PASS")
        draw = result["B-H"]["drawdown"]
        turn = result["B-H"]["turnover"]
        self.assertEqual((draw["low"], draw["high"]), (Fraction(7, 144), Fraction(49, 720)))
        self.assertEqual((turn["low"], turn["high"]), (Fraction(7, 24), Fraction(3, 8)))
        self.assertEqual((draw["low_id"], draw["high_id"]), (1, 0))
        self.assertEqual((result["K-B"]["drawdown"]["low_id"],
                          result["K-B"]["drawdown"]["high_id"]), (0, 0))
        self.assertEqual(result["K-H"], result["B-H"])

    def test_strict_limits_and_probability_of_joint_event(self):
        result = account(*example())["B-H"]
        self.assertEqual(result["bad_drawdown"]["high"], Fraction(13, 36))
        self.assertEqual(result["bad_turnover"]["high"], Fraction(25, 36))
        self.assertEqual(result["bad_both"]["high"], Fraction(1, 4))
        self.assertEqual(result["bad_either"]["high"], Fraction(29, 36))
        self.assertEqual(result["bad_both"]["series"], Fraction(1, 9))
        self.assertEqual(result["bad_both"]["separated"], 0)
        self.assertEqual(result["joint_cells"], [{"regime": 2, "access": "series_1"}])
        self.assertEqual(result["cell_extremes"]["drawdown"]["high"], {
            "regime": 2, "access": "series_1", "value": Fraction(3, 20),
        })

    def test_missing_value_only_affects_laws_that_put_mass_on_it(self):
        cells, vertices, benchmarks = example()
        cells[12]["B"]["turnover"] = None
        result = account(cells, vertices, benchmarks)
        self.assertEqual(result["status"], "UNKNOWN")
        pair = result["B-H"]
        self.assertEqual(pair["drawdown"]["high"], Fraction(49, 720))
        self.assertIsNone(pair["turnover"]["high"])
        self.assertIsNone(pair["bad_both"]["series"])
        self.assertEqual(pair["bad_both"]["separated"], 0)

    def test_rejects_misaligned_cells_and_invalid_mass(self):
        cells, vertices, benchmarks = example()
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            account(cells[1:] + cells[:1], vertices, benchmarks)
        broken_law = (Fraction(0),) * len(feed.KEYS)
        with self.assertRaisesRegex(ValueError, "^STOP$"):
            account(cells, [broken_law], benchmarks)


if __name__ == "__main__":
    unittest.main()
