from fractions import Fraction as Q
import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r148 import feed
from r148.results.sol_4 import api, publication, run


def attach_baseline(signal):
    ordinary = feed.old.pair(signal)
    baseline = feed.solve(signal, ordinary["a"], 0)
    return dict(signal, plans={0: None if baseline is None else {"best": baseline}})


class RepriceTests(unittest.TestCase):
    def test_import_needs_no_feed(self):
        spec = importlib.util.spec_from_file_location("r148_api_test", Path(api.__file__))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertNotIn("feed", vars(module))

    def test_cash_contact_and_one_unit_short(self):
        q = (Q(7, 100), Q(7, 100), Q(1, 20))
        c = (q[0], q[1], Q(0))
        u = Q(1101, 100000)
        e = 1 - sum(c) - (1 + u) * q[-1]
        args = dict(c=c, x=q, e=e, due=Q(0), remaining=Q(3, 4))
        self.assertEqual(feed.rates(api.SLIP_BP), (u, Q(1099, 100000)))
        at = api.reprice(attach_baseline(args))
        self.assertEqual(at["status"], "OK")
        self.assertEqual(at["fixed_free"], 0)
        self.assertEqual(at["stock"], sum(q))
        self.assertGreater(at["fixed_min"], 0)

        tick = Q(1, 10**18)
        row = attach_baseline(dict(args, e=e + tick))
        edge = api.reprice(row)
        self.assertEqual(edge["fixed_free"], -tick)
        self.assertEqual(edge["stock"], sum(q) - tick / (1 + u))
        self.assertEqual(row["plans"][0]["best"]["q"], q)
        self.assertGreater(edge["fixed_min"], 0)
        self.assertEqual(run._violations(api._scenario(row)[2]), ("CASH",))

    def test_cost_at_exit_and_overlap(self):
        q = (Q(7, 100),) * 2
        args = dict(c=(Q(0),) * 2, x=q, e=Q(0), due=Q(0), remaining=Q(0))
        base = feed.point(args, q, 0)
        row = attach_baseline(dict(args, due=base["margins"][0], remaining=base["margins"][1]))
        _, _, fixed, best = api._scenario(row)
        current_extra = Q(1001, 100000) * sum(q)
        exit_extra = Q(999, 100000) * Q(3, 4) * max(q)
        self.assertEqual(fixed["margins"][:2], (-current_extra, -current_extra - exit_extra))
        self.assertEqual(run._violations(fixed), ("D1", "D2"))
        self.assertGreaterEqual(min(*best["margins"], best["free"]), 0)

    def test_unfinanceable_full_sale_is_stop(self):
        row = attach_baseline(dict(c=(), x=(), e=Q(1), due=Q(999, 1000), remaining=Q(0)))
        self.assertEqual(row["plans"][0]["best"]["stock"], 0)
        closed = api._scenario(row)
        self.assertEqual(run._violations(closed[2]), ("D1",))
        self.assertEqual(
            api.reprice(row),
            dict(status="STOP", stock=None, fixed_free=None, fixed_min=None),
        )
        self.assertEqual(api.reprice({"plans": {0: None}}), api.reprice(row))

    def test_prior_cash_reduces_purchases_at_same_retention(self):
        q = (Q(6, 100),) * 4 + (Q(5, 100),) * 2
        c = (Q(7, 100),) * 4 + (Q(0),) * 2
        row = attach_baseline(dict(c=c, x=q, e=Q(68, 100), due=Q(0), remaining=Q(3, 4)))
        signal, ordinary, fixed, best = api._scenario(row)
        full = feed.solve(signal, ordinary["a"], 100, api.SLIP_BP)
        self.assertEqual(fixed["free"], Q(-4, 10000))
        self.assertEqual(best["buys"], Q(4, 100) / Q(101101, 100000))
        self.assertEqual(best["stock"] - best["buys"], Q(24, 100))
        self.assertEqual(full["stock"], Q(34, 100))
        self.assertEqual(full["sells"], best["sells"])


class PublicationTests(unittest.TestCase):
    def test_known_constant_and_prior_sum_cannot_reveal_four_months(self):
        days = range(40)
        prior = [Q(i % 5, 1000) for i in days]
        many = [Q((i % 7) ** 2, 1000) for i in days]
        changed = [Q(i < 4, 100) for i in days]
        residual = [x + 1 + d for x, d in zip(prior, changed, strict=True)]
        sibling = [x - y + d for x, y, d in zip(many, prior, changed, strict=True)]
        result = publication.supported_means(
            [prior],
            {"constant": residual, "sparse": changed, "ok": many, "sibling": sibling},
            len(days),
        )
        self.assertEqual(result["constant"]["reason"], "DISCLOSURE")
        self.assertEqual(result["sparse"]["reason"], "LOW_SUPPORT")
        self.assertEqual(result["ok"]["status"], "OK")
        self.assertEqual(result["sibling"]["reason"], "DISCLOSURE")
        for suppressed in ("constant", "sparse", "sibling"):
            self.assertIsNone(result[suppressed]["pp"])


if __name__ == "__main__":
    unittest.main()
