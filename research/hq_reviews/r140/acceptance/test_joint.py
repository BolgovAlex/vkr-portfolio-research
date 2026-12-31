import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r140.results.sol_4.app import file_result
from r140.results.sol_1.api import quota


class Joint(unittest.TestCase):
    def test_last_share(self):
        p = HERE.parents[1] / "r139/results/sol_4/examples/partial.json"
        examples = HERE.parent / "results/sol_4/examples"
        wait = file_result(p, examples / "wait.json")
        self.assertEqual(wait["status"], "WAIT")
        self.assertFalse(wait.get("buys"))
        allowed = file_result(p, examples / "release.json")
        self.assertEqual(allowed["status"], "RELEASE")
        self.assertEqual(allowed["buys"], [dict(label="Покупка A", quantity=700)])
        self.assertEqual(allowed["restrictions"]["order_submission"], "STOP")

    def test_quota(self):
        self.assertIs(quota(24, 22, None, 3)["fits_three"], False)
        self.assertIsNone(quota(24, 21, None, 3)["fits_three"])
        self.assertTrue(quota(24, 21, 21, 3)["fits_three"])


if __name__ == "__main__":
    unittest.main()
