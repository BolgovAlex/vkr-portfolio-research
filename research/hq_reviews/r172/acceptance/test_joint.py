from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from r172.results.sol_2 import app


class Check(unittest.TestCase):
    def test_equal_cash(self):
        capital, names, prices, p = app.plan_from(app.SAMPLE)
        self.assertEqual(p["cash"] * capital, app.Q("89189.2"))
        self.assertEqual(sum(p["v"][0]), sum(p["v"][1]))
        with self.assertRaises(app.MissingOutcome):
            app.mark(prices, names, p, {})

    def test_sparse_triangle(self):
        rows = []
        for i in range(270):
            pairs = {key: joint.feed.empty() for key in joint.feed.PAIRS}
            if i < 205:
                rates = dict(B=app.Q("0.4"), H=app.Q("0.1"), M=app.Q("-0.3"))
                for key in joint.feed.PAIRS:
                    size = app.Q(".04") if "M" in key and i == 0 else app.Q(".08")
                    factors = tuple(1 + size * (rates[k] - joint.feed.F) for k in key)
                    pairs[key].update(
                        g=factors, amount=size, d=joint.feed.spread(*factors)
                    )
            rows.append(dict(day=i, ready=i < 205, pairs=pairs))
        for report in joint.mixture(rows).values():
            for field in ("half_first", "half_second", "jensen"):
                self.assertIsNone(report[field])

    def test_conflict(self):
        parts = {role: joint.saved(role) for role in joint.ROLES}
        parts["sol_1"]["BH"]["blocks"]["6"] = None
        with self.assertRaisesRegex(ValueError, "подавление"):
            joint.report(parts)

    def test_unknown(self):
        with (
            patch.object(sys, "argv", ["joint.py", "."]),
            patch.object(
                joint, "calculate", side_effect=ValueError("UNKNOWN - fixture")
            ),
        ):
            with self.assertRaises(SystemExit) as caught:
                joint.cli()
            self.assertEqual(
                str(caught.exception), "UNKNOWN - нет обязательного исхода"
            )

    def test_limit(self):
        d = joint.feed.DELTA
        self.assertEqual(joint.decision(0, -d, d), "UNCERTAIN")
        self.assertEqual(joint.decision(0, -d / 2, d / 2), "EQUIVALENT")
        self.assertEqual(joint.decision(d, 0, 2 * d), "UNCERTAIN")
        self.assertEqual(joint.decision(d, d / 2, 2 * d), "FIRST")


if __name__ == "__main__":
    unittest.main()
