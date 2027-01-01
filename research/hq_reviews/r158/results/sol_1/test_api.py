from math import fsum
import unittest

from api import BLOCKS, _limits_failed, feed, turnover
from run import public_result


def signal(joint, hist, c=(0.12, 0.02, 0.08), e=0.04, z=(0.09, 0.08, 0.06)):
    ends = feed.line.ends(c, e, z, feed.RATE)
    lambdas = dict(joint=joint, hist=hist, robust=0.625, half=0.5, full=1.0)
    weights = {name: feed.line.blend(ends["y"], ends["z"], lam) for name, lam in lambdas.items()}
    turns = {name: feed.line.turnover(c, e, w) for name, w in weights.items()}
    return dict(ends, c=c, e=e, t=feed.RATE, lambdas=lambdas, weights=weights, turn=turns)


class TurnoverTests(unittest.TestCase):
    def test_paired_statistic_keeps_forced_exits_in_270(self):
        costly = signal(0.75, 0.25)
        floor = signal(0.0, 0.0)
        exit_only = signal(0.0, 0.0, c=(), e=0.37, z=())
        self.assertAlmostEqual(costly["turn"]["full"], 0.15)
        self.assertAlmostEqual(floor["turn"]["joint"], 0.09003)
        self.assertAlmostEqual(costly["turn"]["half"], 0.120015)
        self.assertAlmostEqual(fsum(costly["weights"]["joint"]), 0.23)
        self.assertGreater(costly["c"][0], costly["u"])
        self.assertAlmostEqual(floor["weights"]["joint"][0], costly["u"])
        self.assertEqual(set(exit_only["turn"].values()), {0.37})

        rows = (costly, floor, exit_only) * 90
        report = turnover(rows)
        self.assertEqual({key: value for key, value in report.items() if key != "effects"}, {
            "optional": 180, "floor": 90, "boosted": 90, "above_half": 90, "limits_failed": 0,
        })
        for block in ("6", "3", "12"):
            self.assertEqual(report["effects"]["full"][block]["n"], 270)
            self.assertAlmostEqual(report["effects"]["full"][block]["mean"], -0.0249875)

    def test_limits_apply_to_capital_after_fee(self):
        eight = (0.1,) * 8
        self.assertTrue(_limits_failed(feed.execution({
            "c": (0.0,) * 8, "e": 0.2, "t": feed.RATE, "weights": {"joint": eight},
        }, "joint")))
        state = signal(0.5, 0.5, c=(0.0,), e=0.25, z=(0.1,))
        order = feed.execution(state, "joint")
        self.assertAlmostEqual(order.largest, 0.1 * (1 - order.fee))
        self.assertFalse(_limits_failed(order))

    def test_missing_forced_sales_fail_packet_identity(self):
        row = signal(0.0, 0.0, c=(), e=0.37, z=())
        row["turn"]["joint"] = 0.0
        with self.assertRaisesRegex(ValueError, "выходы"):
            turnover([row])

    def test_public_intervals_hide_sparse_recoverable_difference(self):
        rows = [
            {"turn": {"robust": 0.6, "half": 0.6 + (0.01 if i < 4 else 0),
                      "full": 0.8, "hist": 0.4, "joint": 0.45}}
            for i in range(270)
        ]
        effects = {}
        for control in feed.CONTROLS:
            values = [row["turn"]["joint"] - row["turn"][control] for row in rows]
            effects[control] = {str(b): feed.interval(values, b) for b in BLOCKS}
        report = dict(limits_failed=0, effects=effects)
        effects["full"]["3"]["support"] = (270, 4, 270)
        published = public_result(rows, report)["effects"]
        for control in ("robust", "half"):
            self.assertTrue(all(value is None for value in published[control].values()))
        self.assertIsNone(published["full"]["3"])
        self.assertEqual(set(published["full"]["6"]), {"mean", "low", "high"})
        self.assertAlmostEqual(published["full"]["6"]["mean"], -0.35)
        self.assertEqual(effects["full"]["3"]["support"], (270, 4, 270))
