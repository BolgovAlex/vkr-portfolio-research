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


class Failure(unittest.TestCase):
    def test_isolated_close(self):
        job = signal()
        states = {k: initial() for k in j.BOOKS}
        tracks = {k: [] for k in j.BOOKS}
        orders = {k: j.decision(job, None, "E", states[k]) for k in j.BOOKS}
        orders["H"]["x"] = (-0.2,) * 8
        failures = {}
        j.close_books(job, orders, states, tracks, failures, (0.0,) * 8)
        self.assertEqual(list(failures), ["H"])
        self.assertEqual(failures["H"]["signal"], job["day"])
        self.assertEqual([len(tracks[k]) for k in j.BOOKS], [0, 1, 1, 1])

    def test_missing_common_observation(self):
        from unittest.mock import patch

        d = j.feed.FIRST
        job = dict(
            day=d, end=j.feed.CALENDAR[1], keys=(), links={}, good=0, ready=False
        )
        row = {"day": d, "good": 0, "ready": "NO"}
        with (
            patch.object(j.feed, "school", return_value=[(job, ())]),
            patch.object(j.feed, "outcomes", return_value=[{}]),
            patch.object(j, "source", return_value=[row]),
        ):
            tracks, cache, failures, _ = j.balances(None)
        self.assertEqual(len(failures), 4)
        self.assertEqual(len(cache[0]["orders"]), 4)
        self.assertTrue(
            all(v["stage"] == "outcome" and v["signal"] == d for v in failures.values())
        )
        self.assertEqual(j.report(tracks, failures, {})["strict"]["months"], 0)

    def test_isolated_nominal_size(self):
        from unittest.mock import patch
        from contextlib import ExitStack

        d = j.LATE
        end = j.feed.CALENDAR[j.feed.DAYS.index(d) + 1]
        job = {"day": d, "end": end}
        frame = {"start": d, "day": end}
        orders = {"H": {"nav": 0}, "B": {"nav": 100000}}
        row = dict(
            prior="STRICT",
            positive=0,
            missing=0,
            zero=0,
            targets=0,
            transferred=0,
            censored=0,
            transfer_unknown=0,
        )
        parts = dict(unpriced=0, whole=0, rounding=0, cash=1, buy_fee=0, reserve=1)
        errors = []
        with ExitStack() as stack:
            for name in ("jobs", "signals"):
                stack.enter_context(patch.object(j.feed, name, return_value=[job]))
            stack.enter_context(patch.object(j.feed, "accounts", return_value=[frame]))
            stack.enter_context(patch.object(j, "source", return_value=[{}]))
            stack.enter_context(patch.object(j, "holding_input", return_value=None))
            stack.enter_context(
                patch.object(
                    j, "practical", side_effect=[ValueError("size"), (row, parts)]
                )
            )
            rows, summary = j.positions(None, [dict(day=d, orders=orders)], errors)
        self.assertEqual(summary["B"]["starts"], 1)
        self.assertEqual(rows[0]["book"], "B")
        self.assertEqual(rows[0]["shared"], "UNKNOWN")
        self.assertEqual((errors[0]["book"], errors[0]["signal"]), ("H", d))
