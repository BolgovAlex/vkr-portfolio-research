import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joint import feed, verdict

D = feed.DELTA


def grade(mean, low, high, other=True):
    v = dict(mean=mean, low=low, high=high)
    return verdict(dict(fixed=v, past=v if other else None))


class Boundaries(unittest.TestCase):
    def test_strict(self):
        self.assertEqual(grade(0, -D / 2, D / 2), "CLOSE")
        self.assertEqual(grade(0, -D, D / 2), "INCONCLUSIVE")
        self.assertEqual(grade(0, -D / 2, D), "INCONCLUSIVE")

    def test_both(self):
        self.assertEqual(grade(D, D / 2, D * 2), "JOINT")
        self.assertEqual(grade(-D, -2 * D, -D / 2), "CONTROLS")
        self.assertEqual(grade(D, 0, D * 2), "INCONCLUSIVE")
        self.assertEqual(grade(D, D / 2, D * 2, False), "UNKNOWN")
        self.assertEqual(
            verdict(
                dict(
                    fixed=dict(mean=2 * D, low=D, high=3 * D),
                    past=dict(mean=0, low=-D / 2, high=D / 2),
                )
            ),
            "INCONCLUSIVE",
        )


if __name__ == "__main__":
    unittest.main()
