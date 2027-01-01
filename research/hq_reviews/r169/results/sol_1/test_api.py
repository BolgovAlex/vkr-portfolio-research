import unittest

from api import _continuous, feed, frontiers


Q = feed.Q


def sample_risks(multiplier=1):
    h = [Q(".03") * multiplier] * 50
    b = [Q(".09") * multiplier] + [Q(0)] * 49
    return feed.risks(h, b)[0]


def book(x, c, e, risk):
    state = {"x": x, "c": c, "e": e, "risk": risk}
    state["k"] = feed.choose(state)
    return state


def active(state):
    return {"ready": True, "books": dict.fromkeys(feed.BOOKS, state)}


class FrontierTests(unittest.TestCase):
    def test_stricter_risk_eliminates_a_tail_of_steps(self):
        risk = sample_risks()
        state = book((Q(".09"),), (Q(".04"),), Q(".02"), risk)
        common, limits = _continuous(state)
        self.assertEqual(common, 1)
        self.assertEqual(limits["MAX"], 1)
        self.assertEqual(limits["ROBUST"], (feed.BUDGET + feed.F * Q(".02")) / (risk["ROBUST"] + feed.F * Q(".09")))
        h = frontiers((active(state), {"ready": False}))["H"]
        self.assertEqual((h["active"], h["gap"], h["continuous_cut"], h["cut"], h["mix_cut"]), (1, 1, 1, 1, 1))
        self.assertEqual(h["false_steps"], 617)
        self.assertEqual(h["full"], dict(H=1, B=1, MIX=1, MAX=1, ROBUST=0))

    def test_exact_budget_at_fee_kink_includes_boundary(self):
        e = Q(".02")
        risk_at_half = 2 * (feed.BUDGET - feed.F * e)
        risk = dict.fromkeys(feed.ARMS, risk_at_half)
        state = book((Q(".1"),), (Q(".05"),), e, risk)
        _, limits = _continuous(state)
        self.assertEqual(set(limits.values()), {Q(1, 2)})
        self.assertTrue(feed.fits(feed.trade(state, 5000), risk_at_half))
        self.assertFalse(feed.fits(feed.trade(state, 5001), risk_at_half))
        self.assertEqual(frontiers((active(state),))["H"]["false_steps"], 0)

    def test_continuous_cut_can_leave_the_grid_unchanged(self):
        e = Q(".01")
        cap_target = Q(".1")
        robust_limit = Q(19999, 20000)
        fee = feed.F * (e + (1 - robust_limit) * cap_target)
        scale = (feed.BUDGET - fee) / robust_limit / sample_risks()["ROBUST"]
        state = book((cap_target,), (cap_target,), e, sample_risks(scale))
        common, limits = _continuous(state)
        self.assertEqual(limits["ROBUST"], robust_limit)
        self.assertEqual(limits["MAX"], common)
        self.assertGreater(common, robust_limit)
        h = frontiers((active(state),))["H"]
        self.assertEqual((h["gap"], h["continuous_cut"], h["cut"], h["false_steps"], h["common_cap"]), (1, 1, 0, 0, 1))

    def test_common_stock_limit_can_remove_the_continuous_cut(self):
        x = (Q(".09"),) * 9
        e = Q(".02")
        state = book(x, (Q(0),) * len(x), e, sample_risks(Q(1, 2)))
        common, limits = _continuous(state)
        self.assertEqual(common, (1 - feed.F * e) / ((Q(5, 4) + feed.F) * sum(x)))
        self.assertEqual(set(limits.values()), {common})
        h = frontiers((active(state),))["H"]
        self.assertEqual((h["gap"], h["continuous_cut"], h["cut"], h["common_cap"]), (1, 0, 0, 1))
