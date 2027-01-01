import sys
import unittest
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r192 import feed
from r192.results.sol_1.api import admission, study


def synthetic_cells():
    return [
        {
            "regime": regime,
            "access": access,
            "H": {"nav": D(100000)},
            "B": {"nav": D({"series_0": 75000, "separated_0": 70000}.get(access, 100000))},
            "K": {"nav": D(70000 if access == "series_0" else 100000)},
        }
        for regime, access in feed.KEYS
    ]


class AdmissionTest(unittest.TestCase):
    def setUp(self):
        self.benchmarks = feed.benchmarks()
        self.a, self.b = self.benchmarks["series"], self.benchmarks["separated"]

    def test_strict_loss_and_exact_five_percent_cut(self):
        result = admission(synthetic_cells(), [self.a, self.b], self.benchmarks)
        self.assertEqual(D(result["B"]["series"]), 0)
        self.assertEqual(D(result["B"]["separated"]), D(".25"))
        proof = result["conditional"]["B-H"]
        self.assertEqual(proof["low_mix"], [{"id": 0, "weight": "4/5"}, {"id": 1, "weight": "1/5"}])
        with localcontext() as ctx:
            ctx.prec = 60
            target = 2000 * D(".75").ln() + 500 * D(".70").ln()
            self.assertAlmostEqual(D(proof["low"]), target, places=22)

        exact = tuple((4 * a + b) / 5 for a, b in zip(self.a, self.b))
        result = admission(synthetic_cells(), [self.a, self.b, exact], self.benchmarks)
        self.assertEqual(result["conditional"]["B-H"]["low_mix"], [{"id": 2, "weight": "1"}])

    def test_individual_passes_can_have_no_common_law(self):
        result = admission(synthetic_cells(), [self.a, self.b], self.benchmarks)
        self.assertEqual(result["B"]["admission"], "SOMETIMES")
        self.assertEqual(result["K"]["admission"], "SOMETIMES")
        proof = result["joint"]["K-B"]
        self.assertIs(proof["feasible"], False)
        self.assertEqual(D(proof["min_second_bad_mass"]), D(".20"))
        self.assertEqual(D(proof["first_bad_mass_at_minimum"]), D(".05"))

    def test_unknown_objective_keeps_known_admission(self):
        cells = synthetic_cells()
        cells[0]["H"]["nav"] = None
        result = admission(cells, [self.a, self.b], self.benchmarks)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["H"]["admission"], "UNKNOWN")
        self.assertIs(result["conditional"]["B-H"]["feasible"], True)
        self.assertIsNone(result["conditional"]["B-H"]["low"])
        self.assertIsNone(result["joint"]["B-H"]["feasible"])

    def test_archived_minimum_and_joint_admission(self):
        result = study()
        proof = result["conditional"]["B-H"]
        self.assertEqual(round(D(proof["low"]), 8), D("212.69639952"))
        self.assertEqual(proof["low_mix"], [{"id": 0, "weight": "1/10"}, {"id": 56, "weight": "9/10"}])
        self.assertEqual(result["H"]["admission"], "NEVER")
        self.assertIs(result["joint"]["K-B"]["feasible"], True)
        self.assertEqual(result["joint"]["K-B"]["minimum_mix"], [{"id": 0, "weight": "1"}])
        self.assertIs(result["joint"]["B-H"]["feasible"], False)


if __name__ == "__main__":
    unittest.main()
