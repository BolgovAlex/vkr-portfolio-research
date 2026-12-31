"""Вложенные составы и баланс денег на условной базе"""

import sys
import unittest
from collections import Counter, defaultdict
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r129 import feed
from r129.results.astra import api, metrics


class Weights(unittest.TestCase):
    def test_exact_mass_against_vectors(self):
        for m, n in [(0, 0), (0, 4), (7, 8), (2, 20), (8, 9), (167, 248)]:
            def vector(size):
                w = Q(1, 10) if size <= 8 else Q(4, 5 * size)
                return [w] * size + [Q()] * (n - size) + [1 - size*w]

            before, after = vector(m), vector(n)
            gap = metrics.compare(feed.FIRST, "full", "fill", m, n)
            self.assertEqual(gap["added"], sum(after[m:n]))
            self.assertEqual(gap["from_cash"], before[-1] - after[-1])
            changes = [abs(x-y) for x, y in zip(before, after, strict=True)]
            self.assertEqual(gap["equity_l1"], sum(changes[:-1]))
            self.assertEqual(gap["with_cash_l1"], sum(changes))
            self.assertEqual(2*gap["added"], sum(changes))

    def test_cash_boundary(self):
        move = metrics.compare(feed.LAST, "fill", "core", 7, 8)
        self.assertEqual(move["cash_usd"], "10000.00")
        self.assertEqual(move["from_common"], 0)
        self.assertEqual(metrics.unit(0), 0)
        self.assertEqual(metrics.compare(feed.FIRST, "full", "fill", 8, 12)["from_cash"], 0)
        with self.assertRaises(ValueError):
            metrics.compare(feed.FIRST, "full", "fill", 9, 8)

    def test_three_distinct_shortfalls(self):
        items = {f"ZZ{i}": {"permno": str(i) if i < 6 else None, "cusip": None,
                            "values": dict.fromkeys(feed.FIELDS, 0)} for i in range(10)}
        items["ZZ0"]["values"][feed.FIELDS[2]] = None
        items["ZZ1"]["values"][feed.FIELDS[-1]] = None
        signal = {"day": feed.FIRST, "members": items}
        state = api.initial()
        out, _, stats = api.inspect_step(signal, state)
        patterns = defaultdict(Counter)
        date, obs, _ = metrics.count_day(signal, out, stats, state["errors"], patterns)
        self.assertEqual(date["no_key_11"], 4)
        self.assertEqual(date["gap_keys"], 2)
        self.assertEqual(date["gap_core_fields"], 1)
        self.assertEqual(date["gap_aux_fields"], 1)
        self.assertEqual(date["gap_fill"], 4)
        self.assertEqual(date["cash_fill"], Q(3, 5))
        self.assertEqual(metrics.summarize_field(obs[-1:])["group_mae"], "UNKNOWN")
        self.assertEqual(patterns[feed.FIELDS[-1]]["none_filled"], 1)

    def test_no_daily_errors_or_complementary_means(self):
        base: dict = dict.fromkeys(("known", "hidden", "missing", "enough", "allowed",
                                   "refused_gate", "refused_donors", "filled", "in_ready"), 0)

        def release(x):
            rows = [dict(base, day=feed.FIRST, gate="SHORT_HISTORY", paired=100,
                         paired_allowed=0, group_error=10-x, overall_error=20-x),
                    dict(base, day=feed.DAYS[1], gate="ALLOW", paired=1,
                         paired_allowed=1, group_error=x, overall_error=x)]
            public = [metrics.public_field(r) for r in rows]
            for row in public:
                self.assertFalse(any("error" in k or "mae" in k for k in row))
            self.assertEqual(metrics.summarize_field(rows[1:])["group_mae"], "UNKNOWN")
            return public, metrics.summarize_field(rows)

        # Разные одиночные ошибки при тех же итогах неразличимы по публикации
        self.assertEqual(release(Q(1, 4)), release(Q(3, 4)))

    def test_weighted_mae_by_observation(self):
        base: dict = dict.fromkeys(("known", "hidden", "paired", "paired_allowed", "missing", "enough",
                              "allowed", "refused_gate", "refused_donors", "filled", "in_ready"), 0)
        rows = [dict(base, day=feed.FIRST, gate="SHORT_HISTORY", paired=1, group_error=2,
                     overall_error=2),
                dict(base, day=feed.DAYS[1], gate="ALLOW", paired=3, paired_allowed=3,
                     group_error=3, overall_error=6)]
        r = metrics.summarize_field(rows)
        self.assertEqual(r["group_mae"], "1.2500000000")
        self.assertEqual(r["overall_mae"], "2.0000000000")
        self.assertEqual({k for k in r if "mae" in k}, {"group_mae", "overall_mae"})
        self.assertEqual(r["days_allow"], 1)
