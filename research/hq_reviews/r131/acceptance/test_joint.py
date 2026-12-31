import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint as j


def signal():
    return dict(
        day="1996-12-31", end="1997-01-31", ready=True, keys=tuple("abcdefgh"), links={}
    )


def initial():
    return dict(nav=j.START, positions={}, status="STRICT")


class Assembly(unittest.TestCase):
    def test_strict_and_flat(self):
        job = signal()
        state = initial()
        order = j.decision(job, None, "E", state)
        state, row = j.close_month(job, order, state, (None,) + (0.0,) * 7)
        self.assertEqual(row["prior"], "STRICT")
        self.assertEqual(row["status"], "FLAT")
        self.assertAlmostEqual(row["nav"], j.START * (1 - order["fee"]))
        job.update(day=job["end"], end="1997-02-28", links={k: k for k in job["keys"]})
        order = j.decision(job, None, "E", state)
        following, row = j.close_month(job, order, state, (0.0,) * 8)
        self.assertEqual(following["status"], "FLAT")
        self.assertEqual(row["missing"], 0)

    def test_rounding_does_not_remove_exposure(self):
        job = signal()
        state = initial()
        for w, expected in [(0, "STRICT"), (1e-22, "FLAT")]:
            x = (w,) + (0.0,) * 7
            plan = dict(
                nav=j.START, turnover=w, fee=j.feed.FEE * w, x=x, exit=0.0, gap=0.0
            )
            _, row = j.close_month(job, plan, state, (None,) + (0.0,) * 7)
            self.assertEqual(row["status"], expected)

    def test_exit_is_charged_once(self):
        state = initial()
        state["positions"] = {"gone": 0.4}
        job = dict(day="2000-01-31", end="2000-02-29", ready=False, keys=(), links={})
        for b in j.BOOKS:
            p = j.decision(job, None, b, state)
            after, row = j.close_month(job, p, state, ())
            self.assertAlmostEqual(after["nav"], 99988)
            self.assertEqual(after["positions"], {})
            self.assertEqual(row["out"], 0.4)
            self.assertAlmostEqual(j.metrics([row])["cash_effect"], -12)

    def test_identity_change(self):
        job = signal()
        job["links"] = {"a": "old"}
        state = initial()
        state["positions"] = {"a": 0.25, "old": 0.12}
        self.assertEqual(j.decision(job, None, "E", state)["exit"], 0.25)

    def test_tangent_and_fee(self):
        job = signal()
        data = np.full((36, 8), 0.05)
        for code in ("H", "B", "M"):
            point = j.decision(job, data, code, initial())
            self.assertLessEqual(point["gap"], 1e-7)
            self.assertAlmostEqual(
                sum(point["x"]), 0.8 / (1 + 0.8 * j.feed.FEE), places=7
            )

    def test_peak_includes_initial(self):
        row = {
            "nav": 80000.0,
            "end": "1997-01-31",
            "ready": True,
            "fee_usd": 0.0,
            "gap": 0.0,
            "allocation": 0.80,
            "turnover": 0.80,
            "out": 0.0,
            "missing": 0,
        }
        self.assertAlmostEqual(j.metrics([row])["drawdown"], 0.2)
        pair = j.compare(
            {b: [dict(row, nav=88000.0 if b == "B" else 80000.0)] for b in j.BOOKS}, 1
        )
        self.assertAlmostEqual(pair["against_h"]["B"]["log_bp"], 10000 * j.log(1.1))
