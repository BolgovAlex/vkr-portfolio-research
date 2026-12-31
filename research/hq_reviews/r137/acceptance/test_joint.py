import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
import unittest


class Decision(unittest.TestCase):
    def test_primary_and_controls(self):
        positive = dict(lower=1.0, mean=joint.DELTA)
        inconclusive = dict(lower=0.0, mean=joint.DELTA)
        self.assertEqual(
            joint.verdict(positive, positive, [positive, inconclusive]),
            dict(develop=True, growth=True, ml=False),
        )
        self.assertFalse(
            joint.verdict(
                positive, dict(lower=-joint.DELTA, mean=0.0), [positive, positive]
            )["develop"]
        )


if __name__ == "__main__":
    unittest.main()
