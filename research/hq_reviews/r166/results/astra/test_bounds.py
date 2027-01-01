"""Точные проверки на вымышленных счетах без доступа к данным разработки"""

import sys
import unittest
from fractions import Fraction as Q
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r166 import feed
from r166.results.astra.api import _corners, _radius, bounds
from r166.results.astra.run import summarize


def buying(cap, goal=Q(".1")) -> dict:
    return feed.account(
        (0,), (Q(".02"),), (Q(".05"),), 0,
        ((cap, goal), (Q(".08"), Q(".1"))),
    )


def signal(r, book, day) -> dict:
    # За пределами PRIMARY нет плана, замена при проверке других уровней недопустима
    return dict(r, book=book, day=day, plans={feed.PRIMARY: feed.package(r)})


def enumerate_minima(row, p, mode, h, common=False):
    """Перебор u и r независимо от аналитического выбора углов"""
    frozen = row["frozen"]
    outcomes = []
    for u in product(*[(0, c) for c, _ in frozen]):
        cash = row["U"] - sum(u)
        for shifts in product((-h, h), repeat=len(u)):
            if common and len(set(shifts)) > 1:
                continue
            values = [v * (1 + r) for v, r in zip(u, shifts, strict=True)]
            capital = p["B"] + sum(values) - sum(u)
            margins = [p["before"] + cash, p["after"] + cash]
            margins.extend(
                w * capital - q * z
                for q, z, w in zip(p["q"], row["z"], row["w"], strict=True)
            )
            margins.append(feed.STOCK * capital - p["K"] - sum(values))
            for (_, goal), amount in zip(frozen, values, strict=True):
                alpha = goal if mode == "TARGET" else feed.ISSUE
                margins.append(alpha * capital - amount)
            outcomes.append(margins)
    return tuple(map(min, zip(*outcomes, strict=True)))


class BoundTests(unittest.TestCase):
    def test_all_corners_and_grid(self):
        sale = feed.account(
            (2, 0), (Q(".02"), Q(".03")), (0, Q(".08")), Q(".74"),
            ((Q(".09"), Q(".095")), (Q(".08"), Q(".09")), (Q(".04"), 0)),
        )
        for row in (buying(Q(".09905")), sale):
            p = feed.package(row)
            for mode in feed.MODES:
                radius = _radius(row, p, mode)
                self.assertEqual(radius, feed.radius(row, p, mode))
                for bp in (*feed.BPS, 10000):
                    h = Q(bp, 10000)
                    minima = enumerate_minima(row, p, mode, h)
                    self.assertEqual(minima, tuple(_corners(row, p, mode, h)))
                    self.assertEqual(min(minima) >= 0, radius is not None and h <= radius)
                    self.assertEqual(min(minima) >= 0, not feed.failures(row, p, mode, bp))

    def test_common_change_misses_rejection(self):
        row = buying(Q(".09905"))
        p = feed.package(row)
        self.assertEqual(p["B"], Q(".99996"))
        for mode in feed.MODES:
            common = enumerate_minima(row, p, mode, Q(".01"), common=True)
            independent = enumerate_minima(row, p, mode, Q(".01"))
            self.assertEqual(min(common), Q(".00005455"))
            self.assertEqual(min(independent), Q("-.00002545"))
            self.assertEqual(_radius(row, p, mode), Q(".000946") / Q(".097145"))

    def test_touch_and_both_sides(self):
        cap = Q(".099916") / Q("1.009")
        row = buying(cap)
        self.assertEqual(_radius(row, feed.package(row), "LIMIT"), Q(".01"))
        eps = Q(1, 10**20)
        rows = [signal(buying(cap + d), "H", i) for i, d in enumerate((-eps, 0, eps))]
        counts = bounds(rows)["H"]["LIMIT"]
        self.assertEqual(counts["100"], dict(
            n=3, passed=2, actions=2, buys=2, rejected_zero=0, touch=1, lost=1,
        ))
        self.assertEqual(counts["500"]["lost"], 3)
        self.assertEqual(counts["10"]["passed"], 3)

    def test_zero_radius_rejection_and_cap(self):
        accounts = [
            feed.account((), (), (), 0, ((Q(c), Q(".1")),))
            for c in (".1", ".101", ".01")
        ]
        rows = [signal(r, "H", i) for i, r in enumerate(accounts)]
        self.assertEqual([_radius(r, feed.package(r), "TARGET") for r in accounts], [0, None, 1])
        table = bounds(rows)["H"]["TARGET"]
        self.assertEqual(table["0"], dict(
            n=3, passed=2, actions=0, buys=0, rejected_zero=1, touch=1, lost=0,
        ))
        self.assertEqual(table["10"]["lost"], 1)
        self.assertEqual(table["1000"]["passed"], 1)

    def test_known_stocks_and_money(self):
        r = feed.account((0,), (Q(".0995"),), (Q(".1"),), 0, ((Q(".04"), Q(".1")),))
        p = feed.package(r)
        self.assertEqual(_radius(r, p, "LIMIT"), Q(".0049005") / Q(".04"))
        basket = feed.account((), (), (), 0, ((Q(".0798"), Q(".08")),) * 10)
        self.assertEqual(_radius(basket, feed.package(basket), "LIMIT"), Q(".002") / Q(".1596"))
        for key in ("before", "after"):
            invalid = dict(p, **{key: -Q(1, 10000)})
            self.assertIsNone(_radius(r, invalid, "LIMIT"))

    def test_actions_and_joint_criterion(self):
        zero_goal = buying(Q(".02"), Q(0))
        only_exit = feed.account((), (), (), Q(".7"), ((Q(".03"), 0),))
        sale = feed.account((1,), (Q(".07"),), (0,), 0, ((Q(".04"), 0),))
        rows = [signal(zero_goal, "H", 1), signal(only_exit, "H", 2)]
        self.assertEqual(summarize(rows)["hypothesis"], "UNKNOWN")
        rows.append(signal(only_exit, "M", 1))
        self.assertEqual(summarize(rows)["hypothesis"], "NOT_SUPPORTED")
        rows.append(signal(sale, "M", 2))
        report = summarize(rows)
        self.assertEqual(report["hypothesis"], "SUPPORTED")
        self.assertEqual(report["primary"]["H"]["extra_buys"], 1)
        self.assertEqual(report["primary"]["M"]["extra_buys"], 0)
        for book in ("H", "M"):
            self.assertEqual(report["primary"][book]["extra_actions"], 1)
            self.assertEqual(report["result"][book]["TARGET"]["100"]["rejected_zero"], 2)
            self.assertEqual(report["result"][book]["LIMIT"]["100"]["passed"], 2)
        self.assertEqual(report["result"]["B"]["LIMIT"]["100"]["n"], 0)


if __name__ == "__main__":
    unittest.main()
