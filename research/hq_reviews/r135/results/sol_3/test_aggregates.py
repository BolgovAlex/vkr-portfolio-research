from copy import deepcopy
from math import fsum
import unittest

from run import METHODS, collect, counters, economics, matched, stress, summarize
from test_buffers import example


def observation(end, nav, *, d=0.01, lost=(1, 0), actual=(0.10, None), next_ready=True):
    row = example(d=d, lost=lost, actual=actual)
    row["order"].update(nav=nav, prior="STRICT")
    row.update(
        end=end, ready=True, rank_ok=True, link_ok=True, next_ready=next_ready,
        weights={"keep": row["weights"]["keep"], **dict.fromkeys(METHODS, row["weights"]["logit"])},
        moves=dict.fromkeys(METHODS, row["moves"]["logit"]),
    )
    return row


class AggregationTests(unittest.TestCase):
    def test_strict_scope_is_fixed_before_following_outcomes(self):
        old = observation("2019-06-28", 100_000, lost=None, next_ready=None)
        before = summarize([old], "2019-06-28")
        after = summarize([old, observation("2019-07-31", 100_000)], "2019-06-28")
        self.assertEqual(before["scope"]["strict_link_ok"], 1)
        self.assertEqual(after["scope"]["strict_link_ok"], 1)
        self.assertEqual(before["support"][0], after["support"][0])
        unsupported = before["support"][0]
        self.assertEqual(unsupported["future_unknown"], 1)
        self.assertEqual(unsupported["money_limit_known"], 1)
        self.assertEqual(before["economics"][0]["common"], 0)

    def test_matched_dollars_are_weighted_and_keep_zero_actions(self):
        win = observation("2019-01-31", 100_000, actual=(0.10, None))
        lose = observation("2019-02-28", 200_000, d=0.005, lost=(0, 1),
                           actual=(None, 0.20), next_ready=False)
        none = observation("2019-03-29", 50_000, d=0, actual=(None, None))
        unmatched = observation("2019-04-30", 600_000, actual=(None, None))
        _, windows = collect([win, lose, none, unmatched], "2019-06-28")
        common = matched(windows["strict"])
        item = economics("strict", "logit", common)
        self.assertEqual(item["common"], 3)
        self.assertEqual(item["common_moved"], 2)
        self.assertEqual(item["common_next_ready"], 2)
        self.assertEqual(item["common_nav_usd"], 350_000)
        self.assertEqual(item["saving_usd"], -0.03)
        self.assertEqual(item["usd_per_unit_rate"], 2000.60)
        self.assertEqual(item["break_even_bp"], -0.15)
        self.assertEqual(item["stress_10bp_usd"], 2.00)

    def test_exposure_equality_and_price_perturbation(self):
        row = observation("2019-06-28", 100_000)
        cap = 0.1 * (1 - row["order"]["fee"])
        x = (0.08, cap - 0.01)
        row["order"].update(x=x, c=(0.06, x[1]))
        row["weights"] = {"keep": x, **dict.fromkeys(METHODS, (0.07, cap))}
        _, windows = collect([row], "2019-06-28")
        at_zero = stress("strict", "logit", windows["strict"], 0)
        stress_10 = stress("strict", "logit", windows["strict"], 0.001)
        self.assertEqual(at_zero["joint_ok"], 1)
        self.assertEqual(stress_10["cash_ok_exposure_fail"], 1)
        self.assertEqual(stress_10["joint_ok"], 0)

    def test_common_support_requires_each_method(self):
        row = observation("2019-06-28", 100_000, actual=(0.10, None), lost=(1, 1))
        row["moves"]["tenure"] = None
        row["weights"]["tenure"] = row["weights"]["keep"]
        raw = deepcopy(row)
        _, windows = collect([row], "2019-06-28")
        self.assertEqual(row, raw)
        self.assertEqual(matched(windows["strict"]), [])
        self.assertEqual(windows["strict"][0].results["tenure"][0]["future_saving"], 0.0)

    def test_stop_preserves_observed_scope_without_zeroing_the_error(self):
        def damaged_stream():
            yield observation("2019-06-28", 100_000)
            raise ValueError("SYNTHETIC_GAP")

        scope = counters()
        with self.assertRaisesRegex(ValueError, "SYNTHETIC_GAP"):
            summarize(damaged_stream(), "2019-06-28", scope=scope)
        self.assertEqual(scope["signals"], 1)
        self.assertEqual(scope["strict_link_ok"], 1)

    def test_small_group_cannot_be_recovered_by_subtracting_windows(self):
        regular = [observation("2019-06-28", 100_000)] * 5
        tail = [observation("2019-07-31", 100_000)]
        tables = summarize(regular + tail, "2019-06-28")["economics"]
        logit = {item["window"]: item for item in tables if item["method"] == "logit"}
        self.assertEqual(logit["strict"]["status"], "OK")
        for withheld in ("later", "all"):
            self.assertEqual(logit[withheld]["status"], "SUPPRESSED")
            self.assertIsNone(logit[withheld]["saving_usd"])
        self.assertAlmostEqual(logit["strict"]["saving_usd"], fsum([0.33] * 5))


if __name__ == "__main__":
    unittest.main()
