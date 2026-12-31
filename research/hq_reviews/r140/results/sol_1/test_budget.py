from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from api import quota
from sources import EvidenceError, Sources


class BudgetTest(unittest.TestCase):
    def test_minimum_can_rule_out_three_without_exact_spend(self):
        row = quota(24, 22, None, 3)
        self.assertEqual(row, dict(cap=24, used_min=22, used_max=None, remaining=None, fits_three=False))

    def test_exact_capacity_needs_evidence(self):
        self.assertIsNone(quota(24, 21, None, 3)["fits_three"])
        self.assertIsNone(quota(24, 21, 22, 3)["fits_three"])
        self.assertIs(quota(24, 21, 21, 3)["fits_three"], True)
        self.assertEqual(quota(24, 21, 21, 3)["remaining"], 3)

    def test_one_shared_rule_has_its_own_demand(self):
        self.assertIsNone(quota(6, 4, None, 1)["fits_three"])
        self.assertIs(quota(6, 4, 5, 1)["fits_three"], True)
        self.assertEqual(quota(6, 6, None, 1)["remaining"], 0)
        self.assertIs(quota(6, 6, None, 1)["fits_three"], False)

    def test_untrusted_manifest_is_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "research/hq_reviews/r140/sol_1.sha256"
            path.parent.mkdir(parents=True)
            path.write_text("changed\n")
            with self.assertRaises(EvidenceError):
                Sources(root)
