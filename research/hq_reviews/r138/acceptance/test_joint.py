import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


class Limits(unittest.TestCase):
    def test_strict_band_and_missing_sale(self):
        self.assertEqual(joint.classify(-joint.LIMIT, 0, 1), "UNKNOWN")
        self.assertEqual(joint.classify(-0.08, -0.05, -0.02), "EQUIVALENT")
        u = dict(c=(0.04,), w=(0,), v=(0,), prices=(None,), e=0.5)
        for key in joint.VARIANTS:
            self.assertIsNone(joint.reconcile(u, key))


if __name__ == "__main__":
    unittest.main()
