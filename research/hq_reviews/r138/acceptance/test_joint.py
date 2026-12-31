import sys
import unittest
from unittest.mock import patch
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

    def test_partial(self):
        plan = dict(v=(0.05,), A=1.0)
        s = {"plans": {("robust"): {"simple": plan}}}
        x = joint.growth(s, (None,), "simple")
        self.assertIsNone(joint.difference(x, 0))
        self.assertIsNone(joint.difference(0, x))
        self.assertEqual(joint.difference(0, 0), 0)
        u = dict(c=(0.04,), w=(0,), v=(0,), prices=(None,), e=0.5, ready=True)
        rows = [dict(u, end="2018-03-29")] * 107 + [dict(u, end="2020-03-31")] * 30
        with (
            patch.object(joint.feed, "nominal", return_value=rows),
            patch.object(joint, "compare", side_effect=ValueError),
        ):
            z = joint.joint(None)
            self.assertEqual(z["fractions"]["status"], "STOP")
            self.assertEqual(z["lots"]["strict"]["conclusion"], "UNKNOWN")
        with (
            patch.object(joint, "amounts", side_effect=ValueError),
            patch.object(joint, "compare", return_value={"ready": 205}),
        ):
            self.assertEqual(joint.joint(None)["fractions"]["ready"], 205)


if __name__ == "__main__":
    unittest.main()
