import unittest

from api import _es, bridges, feed


Q = feed.Q


def paths(*returns):
    return dict.fromkeys(feed.LAWS, (returns,))


def active(book, forecast):
    return dict(ready=True, paths=forecast, books=dict.fromkeys(feed.BOOKS, book))


def decide(c, e, z, forecast):
    book = feed.frame(c, e, z)
    feed.decide(book, forecast, lambda *_: None)
    return book


class BridgeTests(unittest.TestCase):
    def test_paid_ends_can_pass_with_an_unsafe_sales_state(self):
        c, z = (Q(".10"), Q(0)), (Q(".08"), Q(".08"))
        forecast = paths(Q("-.75"), Q(".5"))
        admitted = decide(c, Q(".87"), z, forecast)
        stopped = decide(c, Q(".90"), z, forecast)
        sold = feed.partial(admitted, (Q(0), Q(0)))
        final = feed.partial(admitted, admitted["d"])
        self.assertEqual(_es(forecast, sold), Q(".060267"))
        self.assertLess(_es(forecast, feed.partial(admitted, admitted["chosen"])), feed.BUDGET)
        self.assertEqual(_es(forecast, final), Q(".020291"))
        self.assertLess(final["cash"], 0)
        self.assertGreater(final["final_cash"], 0)
        result = bridges((active(admitted, forecast), active(stopped, forecast)))["H"]
        self.assertEqual(result, dict(
            active=2, prop=1, alloc=0, stop=1, unknown=0, staged=1,
            after_sales=0, exposed=1, whole_segments=0, stage_exposed=1,
        ))

    def test_budget_equality_after_sales_is_safe(self):
        e = Q(".01")
        old = Q(".08")
        forecast = paths((feed.F * e - feed.BUDGET) / old, Q(".5"))
        book = decide((old, Q(0)), e, (old, old), forecast)
        sold = feed.partial(book, (Q(0), Q(0)))
        self.assertEqual(_es(forecast, sold), feed.BUDGET)
        counts = bridges((active(book, forecast),))["H"]
        self.assertEqual((counts["after_sales"], counts["whole_segments"], counts["exposed"]), (1, 1, 0))

    def test_proportional_certificate_does_not_cover_selective_fill(self):
        forecast = paths(Q("-.75"), Q(".5"))
        book = decide((Q(0), Q(0)), Q(0), (Q(".08"), Q(".08")), forecast)
        proportional = feed.partial(book, (Q(".04"), Q(".04")))
        selective = feed.partial(book, (Q(".08"), Q(0)))
        self.assertEqual(proportional["fee"], selective["fee"])
        self.assertEqual(_es(forecast, proportional), Q(".010024"))
        self.assertEqual(_es(forecast, selective), Q(".060024"))
        self.assertEqual(bridges((active(book, forecast),))["H"]["whole_segments"], 1)

    def test_zero_buy_alloc_and_unknown_counted(self):
        calm = paths(Q("-.3"))
        no_buy = decide((Q(".08"),), Q(".03"), (Q(".07"),), calm)
        forecast = paths(Q("-.75"), Q(".5"), Q(0))
        pending = decide((Q(".10"), Q(0), Q(0)), Q(".875"), (Q(".08"),) * 3, forecast)
        allocated = dict(pending)
        witness = {"p": (Q(0), pending["U"], Q(0)), "theta": (1, 0), "w": ((1,), (0,))}
        feed.decide(allocated, forecast, lambda *_: witness)
        self.assertEqual(no_buy["P"], 0)
        counts = bridges((
            active(no_buy, calm), {"ready": False}, active(pending, forecast),
            active(allocated, forecast),
        ))["H"]
        self.assertEqual(counts, dict(
            active=3, prop=1, alloc=1, stop=0, unknown=1, staged=1,
            after_sales=1, exposed=1, whole_segments=1, stage_exposed=1,
        ))
