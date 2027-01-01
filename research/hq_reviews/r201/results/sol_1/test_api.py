"""Авторские проверки видимой границы и неизвестного хвоста"""

from collections import defaultdict
from itertools import combinations_with_replacement
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r201 import feed
from r201.results.sol_1 import api


def _synthetic(n, total, cap, width, tail, side="BUY"):
    mid2 = 20_000
    d, safe = feed.terms(side, mid2)
    p0 = safe - d * cap
    q0, q10 = 2, 2 + n
    g0 = q0 * p0
    return dict(
        symbol="AMZN", side=side, mid2=mid2, d=d, safe=safe,
        p0=p0, p10=p0 + d * width, cap=cap, width=width,
        signal_ns=0, arrival_ns=0, delay_ms=0, shares=100,
        q0=q0, q10=q10, q_hi=100 if tail else q10,
        g0=g0, g10=g0 + n * p0 + d * total, n=n, ticks=total, tail=tail,
    )


class VisibleIntervalTest(unittest.TestCase):
    def assert_witness(self, c, witness, expected):
        self.assertEqual(witness, sorted(witness))
        self.assertLessEqual(len(witness), 4)
        self.assertTrue(all(1 <= u <= c["width"] - int(c["tail"]) and q > 0 for u, q in witness))
        self.assertEqual(sum(q for u, q in witness), c["n"])
        self.assertEqual(sum(u * q for u, q in witness), c["ticks"])
        self.assertEqual(c["q0"] + sum(q for u, q in witness if u <= c["cap"]), expected)

    def test_exact_bounds_and_witnesses_on_small_integer_books(self):
        for tail in (False, True):
            for width in range(1, 6):
                upper = width - int(tail)
                for cap in range(width):
                    for n in range(5):
                        by_sum = defaultdict(set)
                        for prices in combinations_with_replacement(range(1, upper + 1), n):
                            by_sum[sum(prices)].add(sum(u <= cap for u in prices))
                        for total, counts in by_sum.items():
                            side = "SELL" if width % 2 else "BUY"
                            c = _synthetic(n, total, cap, width, tail, side)
                            result = api.interval(c)
                            for key, count in (("lo", min(counts)), ("hi", max(counts))):
                                expected = c["q0"] + count
                                self.assertEqual(result[f"visible_{key}"], expected)
                                self.assert_witness(c, result[f"witness_{key}"], expected)

    def test_tail_can_remain_unknown_or_be_cut_off(self):
        c = _synthetic(3, 6, 2, 3, True)
        result = api.interval(c)
        self.assertEqual((result["visible_lo"], result["visible_hi"]), (5, 5))
        self.assertEqual((result["lo"], result["hi"], result["full"]), (5, 100, feed.UNKNOWN))

        c = _synthetic(3, 11, 2, 5, True, "SELL")
        result = api.interval(c)
        self.assertEqual((result["visible_lo"], result["visible_hi"]), (2, 2))
        self.assertEqual((result["lo"], result["hi"], result["full"]), (2, 2, feed.FAIL))
        self.assertEqual(result["counts_only_full"], feed.UNKNOWN)

    def test_saved_amzn_pair(self):
        c = next(c for c in feed.cases() if c["id"] == "AMZN-36000-BUY-2000-0")
        result = api.interval(c)
        self.assertEqual((result["counts_only_lo"], result["counts_only_hi"]), (119, 910))
        self.assertEqual((result["visible_lo"], result["visible_hi"]), (119, 503))
        self.assert_witness(c, result["witness_lo"], 119)
        self.assert_witness(c, result["witness_hi"], 503)

    def test_all_delays_and_side_results(self):
        summary = api.study()["summary"]
        all_delays = summary["all_delays"]
        self.assertEqual(all_delays["overall"]["full"]["p0"][feed.PASS], 182)
        self.assertEqual(all_delays["overall"]["full"]["with_sum"], {"PASS": 200, "FAIL": 46, "UNKNOWN": 42})
        self.assertEqual(all_delays["by_side"]["BUY"]["new_certain_vs_counts"], 4)
        self.assertEqual(all_delays["by_side"]["SELL"]["new_certain_vs_counts"], 14)
        self.assertEqual(summary["arrivals"]["overall"]["width_removed_share"], "301517/439533")
        largest = summary["largest_certain_by_signal"]
        self.assertEqual(len(largest), 72)
        self.assertEqual(sum(v["with_sum"] == 10_000 for v in largest.values()), 43)

    def test_missing_and_contradictory_aggregate(self):
        c = _synthetic(3, 6, 2, 3, True)
        with self.assertRaisesRegex(ValueError, "^STOP "):
            api.interval(dict(c, ticks=7))
        del c["ticks"]
        with self.assertRaisesRegex(ValueError, "^UNKNOWN "):
            api.interval(c)


if __name__ == "__main__":
    unittest.main()
