import unittest

from api import _summaries, feed, funding
from run import verify_savings


Q = feed.Q


def book(old, target, cash):
    nav = 100
    c = tuple(Q(v) / nav for v in old)
    w = tuple(Q(v) / nav for v in target)
    e = 1 - sum(c) - Q(cash) / nav
    return feed.book(nav, c, w, e)


def row(a, b, saved=None, *, ready=True):
    books = {"H": a, "B": b, "M": b}
    prior = {} if saved is None else saved
    pairs = {
        pair: feed.merge(*(books[book] for book in pair), saved=prior.get(pair, 0))
        for pair in feed.PAIRS
    }
    return dict(books=books, pairs=pairs, ready=ready)


class FundingTests(unittest.TestCase):
    def test_partition_separates_pool_current_and_previous(self):
        idle = book((0, 0), (0, 0), 100)
        one_short = book((0, 0), (8, 0), 5)
        two_short_a = book((0, 9), (9, 0), 2)
        two_short_b = book((9, 0), (0, 9), 2)
        rows = (
            row(idle, idle, ready=False),
            row(one_short, idle),
            row(two_short_a, two_short_b),
            row(one_short, one_short, saved={"HB": 4}),
            row(one_short, one_short),
        )
        result, details = _summaries(rows, detail=True)
        self.assertEqual(funding(rows), result)
        hb = result["HB"]
        self.assertEqual((hb["n"], hb["crossed"], hb["active_crossed"]), (5, 1, 1))
        self.assertEqual(hb["grid"]["0"], {
            "separate_ok": 1, "pool_ok": 2, "lock_ok": 3, "net_ok": 4,
            "pool_only": 1, "current_only": 1, "past_only": 1, "failed": 1,
        })
        extra = details["HB"]["0"]
        self.assertEqual((extra["only_first_short"], extra["only_second_short"], extra["both_short"]), (1, 0, 3))
        self.assertEqual((extra["current_both_short"], extra["past_without_cross"]), (1, 1))

    def test_pool_passes_at_exact_eps(self):
        cost = (1 + feed.F) * 5
        tiny = Q(1, 10**12)
        a = book((0,), (5,), cost - feed.EPS - tiny)
        b = book((0,), (5,), cost - feed.EPS + tiny)
        pair = row(a, b)
        self.assertEqual(feed.gaps(a, b, pair["pairs"]["HB"], 0)["POOL"], feed.EPS)
        counts = funding((pair,))["HB"]["grid"]["0"]
        self.assertEqual((counts["separate_ok"], counts["pool_only"], counts["failed"]), (0, 1, 0))

    def test_sub_eps_crossed_amount_still_affects_the_cash_equation(self):
        cash = (1 + feed.F) * 5 - feed.EPS
        a = book((0, 0), (feed.EPS, 5), cash)
        b = book((feed.EPS, 0), (0, 5), cash)
        pair = row(a, b)
        p = pair["pairs"]["HB"]
        self.assertEqual(p["X"], feed.EPS / 2)
        self.assertEqual(feed.gaps(a, b, p, 0)["LOCK"], feed.EPS)
        hb = funding((pair,))["HB"]
        self.assertEqual((hb["crossed"], hb["grid"]["0"]["current_only"]), (0, 1))

    def test_saving_from_current_signal_is_available_only_later(self):
        a = book((0, 9), (9, 0), 2)
        b = book((9, 0), (0, 9), 2)
        first = row(a, b)
        saving = {pair: p["saving"] for pair, p in first["pairs"].items()}
        idle = book((0, 0), (0, 0), 100)
        valid = row(idle, idle, saved=saving)
        verify_savings((first, valid))
        with self.assertRaisesRegex(ValueError, "Перенос"):
            verify_savings((row(a, b, saved=saving),))
