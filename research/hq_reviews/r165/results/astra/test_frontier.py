"""Вымышленные счета без открытия входов разработки"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r165 import feed
from r165.results.astra.api import frontier
from r165.results.astra.run import summarize


def account(m, z, e="0") -> dict:
    return feed.account(m, tuple(map(Q, z)), (Q(".1"),) * len(m), Q(e))


def signal(book, status, r) -> dict:
    variant = dict(r, plans=feed.plans(r))
    return dict(book=book, status=status, variants=dict.fromkeys(feed.SIZES, variant))


def enumerate_targets(r):
    # Все левые концы ступеней, включая точную единицу при скачке в ней
    edges = {Q(0)}
    for w, z in zip(r["w"], r["z"], strict=True):
        edges.update(k * z / w for k in range(1, w // z + 1))
    return [feed.target(r, t) for t in sorted(edges, reverse=True)]


class FrontierTests(unittest.TestCase):
    def setUp(self):
        z = (".099995", ".099999", ".1")
        self.hole = account((1, 1, 0), z)
        self.many = account((0, 0, 0), z)
        self.advantage = account((0, 0), (".099875", ".0499"), ".89")
        self.ties = account((0, 0), (".05", ".025"))
        self.queue = account((0, 0, 0), (".09988", ".0998", ".09975"), ".8")

    def test_exact_enumeration(self):
        zero_weight = feed.account((1, 0), (Q(".02"), Q(".02")), (0, Q(".1")))
        for r in (self.hole, self.many, self.advantage, self.ties, self.queue,
                  zero_weight, feed.account((), (), ())):
            targets = enumerate_targets(r)
            self.assertEqual(len(set(targets)), len(targets))
            for wait in (False, True):
                allowed = [q for q in targets if feed.order(r, q, wait=wait)["ok"]]
                plan = feed.descend(r, wait=wait)
                self.assertIn(feed.target(r, feed.SAFE), allowed)
                self.assertEqual(plan["q"], allowed[0])
                self.assertEqual(plan["steps"], targets.index(allowed[0]))

    def test_coincident_edges(self):
        self.assertEqual(enumerate_targets(self.ties), [(2, 4), (1, 3), (1, 2), (0, 1), (0, 0)])
        self.assertEqual(feed.descend(self.ties)["steps"], 1)

    def test_nonmonotone_and_open_end(self):
        r = self.hole
        for t, ok in (("0", True), (".99995", False), (".99999", True), ("1", False)):
            self.assertEqual(feed.order(r, feed.target(r, Q(t)))["ok"], ok)
        low, high = Q(0), Q(1)
        for _ in range(15):
            mid = (low + high) / 2
            if feed.order(r, feed.target(r, mid))["ok"]:
                low = mid
            else:
                high = mid
        self.assertLess(high, Q(".99999"))
        self.assertEqual(feed.target(r, low), (0, 0, 0))
        self.assertEqual(feed.descend(r)["q"], (1, 1, 0))

    def test_equal_limit_is_feasible(self):
        # Одна покупка без продаж, z = w(1 - f z)
        w = Q(".1")
        z = w / (1 + w * feed.F)
        for price, expected in ((z, (1,)), (z + Q(1, 10**20), (0,))):
            r = feed.account((0,), (price,), (w,))
            self.assertEqual(feed.descend(r)["q"], expected)

    def test_free_order_beats_proportional(self):
        r = self.queue
        full = feed.order(r, (1, 1, 1))
        self.assertEqual(full["first"], (0, 0, 0))
        self.assertEqual(full["B"], Q(".99860084057"))
        self.assertFalse(full["ok"])
        self.assertEqual(feed.descend(r)["q"], (0, 1, 1))
        first = sum(r["z"][:2])
        second = r["z"][2]
        before = r["cash"] - (1 + feed.F) * first
        after = before + (1 - feed.F) * r["e"] - (1 + feed.F) * (1 + feed.S) * second
        capital = after + first + second
        self.assertGreaterEqual(min(before, after), 0)
        self.assertEqual(capital, Q(".99880072025"))
        self.assertGreaterEqual(capital * Q(".1"), max(r["z"]))

    def test_counters_and_hypothesis(self):
        p = feed.plans(self.advantage)
        self.assertEqual(p["STEP"]["first"], (0, 1))
        self.assertEqual([p[a]["q"] for a in ("STEP", "WAIT", "SAFE")], [(1, 2), (0, 2), (0, 1)])
        rows = [signal("H", "FULL", r) for r in (self.advantage, self.many, self.ties)]
        rows += [signal("M", "PARTIAL", self.hole), dict(book="H", status="STOP")]
        report = summarize(rows)
        self.assertEqual(report["hypothesis"], "UNKNOWN")
        self.assertEqual(report["coverage"]["H"]["STOP"], 1)
        for size in feed.SIZES:
            self.assertEqual(report["result"]["H"]["FULL"][size],
                             dict(n=3, pending=1, more_safe=1, more_wait=1, two_steps=1))
            self.assertEqual(report["result"]["M"]["PARTIAL"][size]["more_safe"], 1)
            self.assertEqual(report["result"]["B"]["FULL"][size]["n"], 0)
        rows.append(signal("M", "FULL", self.many))
        self.assertEqual(summarize(rows)["hypothesis"], "NOT_SUPPORTED")
        rows.append(signal("M", "FULL", self.hole))
        self.assertEqual(summarize(rows)["hypothesis"], "SUPPORTED")

    def test_stop_on_crossed_targets_or_rejection(self):
        for field, value in (("q", (2, 0)), ("ok", False)):
            row = signal("B", "FULL", self.advantage)
            row["variants"]["V"]["plans"]["WAIT"][field] = value
            with self.assertRaisesRegex(ValueError, "STOP"):
                frontier([row])


if __name__ == "__main__":
    unittest.main()
