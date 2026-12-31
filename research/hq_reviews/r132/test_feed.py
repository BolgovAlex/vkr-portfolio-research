"""Синтетические проверки учета и контроль состава подготовленного пакета"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r132 import feed
from r131.results.sol_2.api import advance


class Check(unittest.TestCase):
    def setUp(self):
        self.job = dict(keys=("A", "B"), links={"A": "old"})
        self.order = dict(x=(0.04, 0.07), fee=0.00006)

    def test_round_trip(self):
        job = dict(keys=("A",), links={})
        for bp in feed.BPS:
            s = bp / 10000
            buy = feed.fixed(job, dict(x=(0.08,), fee=0), {}, slip_bp=bp)
            self.assertAlmostEqual(buy["A"], 1 / (1 + 0.08 * (s + 0.0003 * (1 + s))))
            sell = feed.fixed(
                dict(keys=(), links={}), dict(x=(), fee=0), {"A": 0.08}, slip_bp=bp
            )
            self.assertAlmostEqual(sell["A"], 1 - 0.08 * (s + 0.0003 * (1 - s)))

    def test_nominal_control(self):
        pos = {"old": 0.05, "gone": 0.12}
        # Оборот = 0,01 + 0,07 + 0,12
        pt = feed.fixed(self.job, self.order, pos)
        self.assertAlmostEqual(pt["buys"], 0.07)
        self.assertAlmostEqual(pt["sells"], 0.13)
        for v, w in zip(pt["x"], self.order["x"]):
            self.assertAlmostEqual(v, w)
        for answer in ((-1, 0.05), (None, 0.05), (0.5, -0.5)):
            control = advance(self.job, 100, pos, self.order["x"], answer)
            r = feed.settle(self.job, pt, 100, answer)
            for k in ("nav", "cash", "multiplier", "missing_weight"):
                self.assertAlmostEqual(r[k], control[k])
            for k in r["positions"]:
                self.assertAlmostEqual(r["positions"][k], control["positions"][k])

    def test_zero_cost(self):
        p = feed.fixed(self.job, self.order, {}, fee=0)
        self.assertEqual(p["A"], 1)
        self.assertEqual(p["x"][0], 0.04 / (1 - self.order["fee"]))

    def test_unknown(self):
        p = feed.fixed(self.job, dict(x=(0.06, 0), fee=0), {}, fee=0)
        for replacement in (-1, 0, 1):
            r = feed.settle(self.job, p, 100, (None, None), missing=replacement)
            self.assertEqual(r["missing_weight"], 0.06)
            self.assertAlmostEqual(r["nav"], 100 + 6 * replacement)
            self.assertAlmostEqual(r["cash"], 94)
            self.assertEqual(r["positions"]["B"], 0)

    def test_bad_values(self):
        p = feed.fixed(self.job, self.order, {})
        for bp in (True, 2, -1, 101):
            with self.assertRaises(ValueError):
                feed.fixed(self.job, self.order, {}, slip_bp=bp)
        with self.assertRaises(ValueError):
            feed.fixed(self.job, self.order, {}, fee=0, slip_bp=1)
        for bad in ((-1.1, 0), (float("nan"), 0), (), (0,)):
            with self.assertRaises(ValueError):
                feed.settle(self.job, p, 100, bad)

    @unittest.skipUnless(os.environ.get("R132_DATA"), "Только с закрытым пакетом")
    def test_packet(self):
        root = Path(os.environ["R132_DATA"])
        jobs = [j for j, _, _ in feed.records(root)]
        self.assertEqual([j["day"] for j in jobs], list(feed.DAYS))
        self.assertEqual(len(jobs), 300)
        self.assertEqual(sum(j["ready"] for j in jobs), 235)
        self.assertEqual(sum(len(j["keys"]) for j in jobs), 3739)
        self.assertEqual(len(list(feed.records(root, first=feed.LATE))), 137)
        self.assertEqual(
            len(list(feed.records(root, first=feed.FIRST, through=feed.FIRST))), 1
        )


if __name__ == "__main__":
    unittest.main()
