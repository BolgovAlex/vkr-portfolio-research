import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
import unittest


class Decision(unittest.TestCase):
    def test_strict_bound(self):
        d = dict(
            full=dict(turnover_bp=dict(mean=-1), growth_bp=dict(lower=-joint.DELTA)),
            history=dict(growth_bp=dict(mean=5, lower=1)),
            half=dict(growth_bp=dict(mean=5, lower=0)),
        )
        self.assertEqual(joint.verdict(d), dict(develop=False, ml=False))
        d["full"]["growth_bp"]["lower"] = -1
        self.assertEqual(joint.verdict(d), dict(develop=True, ml=False))


if __name__ == "__main__":
    unittest.main()
