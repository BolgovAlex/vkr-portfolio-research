from copy import deepcopy
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r151 import feed
from r151.results.sol_4 import api, run


ZERO = Q(0)


def package(held, target, prices, frozen, free, *, due=Q(3, 5), past=Q(13, 20)):
    C = sum(frozen, ZERO)
    marked = sum((m * z for m, z in zip(held, prices, strict=True) if z is not None), ZERO)
    return dict(
        m=held, z=prices, frozen=frozen, C=C, e=1 - free - C - marked, free0=free,
        due=due, past=past, remaining=max(past, Q(3, 4)),
        plans={
            arm: dict(status="UNKNOWN" if C else "FULL", n=target) for arm in feed.ARMS
        },
    )


class FrontierTests(unittest.TestCase):
    def test_exact_contact_and_first_forbidden_step(self):
        target = (3, 2, 2, 0)
        row = package(
            (0, 0, 4, 0), target, (Q(2, 100), Q(3, 100), Q(1, 40), None),
            (ZERO, ZERO, ZERO, Q(3, 100)), Q(5005, 100000),
        )
        saved = deepcopy(row)
        allowed = (1, 1, 2, 0)
        self.assertEqual(api.frontier(row, "K", feed.PRIMARY), dict(status="TRIM", n=allowed))
        self.assertEqual(row, saved)
        self.assertEqual(feed.scale(row, target, Q(1, 2)), allowed)
        self.assertEqual(feed.scale(row, target, Q(13, 20)), allowed)
        self.assertEqual(feed.scores(row, allowed, feed.PRIMARY)["free"], 0)
        result = api._search(row, "K", feed.PRIMARY)
        self.assertEqual(result.next_scale, Q(2, 3))
        forbidden = feed.scale(row, target, result.next_scale)
        self.assertEqual(forbidden, (2, 1, 2, 0))
        self.assertEqual(feed.scores(row, forbidden, feed.PRIMARY)["free"], Q(-2002, 100000))
        self.assertEqual(feed.signed(row, allowed), (1, 1, -2, None))

    def test_simultaneous_jumps_stay_one_step(self):
        target = (2, 4, 0)
        row = package(
            (0, 0, 0), target, (Q(2, 100), Q(3, 100), None),
            (ZERO, ZERO, Q(3, 100)), Q(3003, 100000),
        )
        bound = api._search(row, "J", feed.PRIMARY)
        self.assertEqual((bound.status, bound.n, bound.next_scale), ("TRIM", (0, 1, 0), Q(1, 2)))
        self.assertEqual(feed.scale(row, target, bound.next_scale), (1, 2, 0))

    def test_frozen_issuer_blocks_even_without_buys(self):
        row = package(
            (0, 0), (0, 0), (None, None), (Q(95, 1000), Q(3, 100)), Q(875, 1000)
        )
        self.assertEqual(api.frontier(row, "K", ZERO), dict(status="KEEP", n=(0, 0)))
        self.assertEqual(api.frontier(row, "K", feed.PRIMARY), dict(status="STOP", n=None))
        trial = run._trial(row, "K", feed.PRIMARY, feed, api)
        self.assertEqual(trial, dict(outcome="STOP", trim_type=None, reasons=("issuer",), frozen=True))
        self.assertEqual(row["plans"]["K"]["status"], "UNKNOWN")

    def test_one_missed_sale_can_block_the_oldest_deadline(self):
        row = package((5,), (0,), (Q(2, 100),), (ZERO,), Q(9, 10), due=Q(99, 100))
        self.assertGreaterEqual(min(feed.scores(row, (0,), feed.PRIMARY, short=False).values()), 0)
        self.assertEqual(api.frontier(row, "J", feed.PRIMARY), dict(status="STOP", n=None))
        trial = run._trial(row, "J", feed.PRIMARY, feed, api)
        self.assertEqual(trial["reasons"], ("due",))
        self.assertFalse(trial["frozen"])

    def test_removed_buys_do_not_create_an_active_empty_package(self):
        row = package((0, 0), (1, 0), (Q(2, 100), None), (ZERO, Q(2, 100)), Q(1, 1000))
        self.assertEqual(api.frontier(row, "J", feed.PRIMARY), dict(status="TRIM", n=(0, 0)))
        trial = run._trial(row, "J", feed.PRIMARY, feed, api)
        self.assertEqual(trial["outcome"], "TRIM_EMPTY")
        self.assertIsNone(trial["trim_type"])

    def test_no_frozen_position_matches_r150(self):
        row = package((0,), (1,), (Q(2, 100),), (ZERO,), Q(1, 10))
        run._r150_check(row, "K", feed)
        results = [api.frontier(row, "K", d) for d in feed.RADII]
        self.assertEqual(results, [dict(status="KEEP", n=(1,))] * 3)


if __name__ == "__main__":
    unittest.main()
