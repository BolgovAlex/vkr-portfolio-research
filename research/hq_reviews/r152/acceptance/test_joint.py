"""Вымышленные проверки включения денежных месяцев и границы раскрытия"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


def trial(value):
    return dict(
        ready=True,
        c=(0.2,),
        e=value,
        choice={"H": "E", "B": "HALF"},
        points={"E": {"A": 0.999, "buys": 0.6}, "HALF": {"A": 0.999, "buys": 0.2}},
        y={"E": -0.1, "HALF": -0.05},
    )


class TestJoint(unittest.TestCase):
    def test_receipt(self):
        r = trial(0)
        empty = dict(
            r,
            ready=False,
            choice={"H": "HALF", "B": "HALF"},
            c=(),
            e=0.3,
            points={"HALF": {"buys": 0}},
        )
        counts = joint.action_counts((r, trial(0.3), empty))
        self.assertEqual(
            (counts["both"], counts["active_both"], counts["switches_both"]), (2, 1, 1)
        )
        self.assertEqual((counts["switches"], counts["wins_after_cost"]), (2, 2))

    def test_scope(self):
        score = dict(n=20, mean=-0.1, low=-0.2, high=0.1, gap_mse=0.23)
        self.assertEqual(set(joint.public_score(score)), {"n", "mean", "low", "high"})


if __name__ == "__main__":
    unittest.main()
