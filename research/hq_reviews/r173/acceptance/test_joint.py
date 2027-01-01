from pathlib import Path
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from r173 import prepare
from unittest.mock import patch


class Check(unittest.TestCase):
    def test_missing_outcome(self):
        plan = {"v": ((1,), (1,)), "fee": 0}
        with self.assertRaisesRegex(ValueError, "UNKNOWN") as lost:
            prepare.previous.outcome(plan, (None,))
        for error, status in (
            (lost.exception, "UNKNOWN - нет обязательного исхода"),
            (FileExistsError("private"), "STOP - подготовка прогнозов"),
        ):
            with (
                patch.object(prepare, "main", side_effect=error),
                patch.object(sys, "argv", ["prepare.py", "private", "out"]),
            ):
                with self.assertRaises(SystemExit) as failure:
                    prepare.cli()
                self.assertEqual(str(failure.exception), status)

    def test_calendar(self):
        rows = [
            dict(day=i, end=i + 1, n=max(i - 1, 0), ready=True, fit=None)
            for i in range(25)
        ]
        joint.calendar(rows)
        rows[-1]["n"] = 24
        with self.assertRaisesRegex(ValueError, "Прогрев"):
            joint.calendar(rows)
        rows[-1]["n"] = 23
        rows.append(
            dict(day=25, end=26, n=24, ready=True, fit={}, pair={"g": (None, 1)})
        )
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            joint.calendar(rows)

    def test_thresholds(self):
        self.assertEqual(joint.feed.choose(1e-10), "H")
        ok = dict(low=1e-6, mean=joint.feed.DELTA, support=(9, 6, 5))
        self.assertEqual(joint.decision([ok, ok], True), "PASS")
        self.assertEqual(joint.decision([ok, dict(ok, low=0)], False), "UNCONFIRMED")
        self.assertEqual(
            joint.decision([ok, dict(ok, mean=joint.feed.DELTA - 1e-12)], True),
            "UNCONFIRMED",
        )
        self.assertEqual(
            joint.decision([ok, dict(ok, support=(9, 4, 5))], False), "UNKNOWN"
        )


if __name__ == "__main__":
    unittest.main()
