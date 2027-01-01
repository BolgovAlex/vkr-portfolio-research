from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r177 import feed
from r177.results.sol_2.api import finish, reconcile, study


prev = feed.prev


def bought_m(*, k, bp=0, submitted=0, filled=0):
    snapshot = prev.first(k)
    state, _ = feed.opening(snapshot, True)
    if submitted:
        order = prev.buys(bp)[-1]
        state, _ = feed.confirm(state, order, submitted, prev.report(order, filled), [])
    return snapshot, feed.settle(state, "after", True)


class FinishTests(unittest.TestCase):
    def test_sale_at_the_50_share_limit_and_no_sale(self):
        for m, sold, claim in (
            (0, 0, 0), (49, 49, 4_748_247_000), (50, 50, 4_845_150_000), (51, 50, 4_845_150_000),
        ):
            with self.subTest(m=m):
                snapshot, second = bought_m(k=0, submitted=m, filled=m)
                self.assertEqual(second["due"], {"div_I": 0})
                paid = feed.settle(second, "third", True)
                old = deepcopy(paid)
                result = finish(paid)
                state = result["state"]
                self.assertEqual(paid, old)
                self.assertEqual(result["sold"], sold)
                self.assertEqual(state["qty"]["M"], m - sold)
                self.assertEqual(state["cash"], paid["cash"])
                self.assertEqual(state["due"], {"sale_M": claim} if m else {})
                self.assertEqual(result["repriced"]["nav"] - result["final"]["nav"], sold * 97_000)
                recon = reconcile(snapshot, 0, (0, 0, 0, m), result)
                self.assertEqual(recon["fees"], m * 100_000 + sold * 97_000)
                self.assertEqual(recon["change_M"], m * -3_000_000)

    def test_repricing_requires_payments_with_no_old_claim(self):
        _, second = bought_m(k=40)
        with self.assertRaisesRegex(ValueError, "Платежи"):
            finish(second)
        paid = feed.settle(second, "third", True)
        with self.assertRaisesRegex(ValueError, "Платежи"):
            finish(paid | {"due": {"sale_A": 0}})
        with self.assertRaisesRegex(ValueError, "Платежи"):
            finish(paid | {"paid": paid["paid"][:-1]})

    def test_reconcile_partial_confirmation_charges_only_the_confirmed_amount(self):
        snapshot, second = bought_m(k=80, bp=100, submitted=79, filled=25)
        paid = feed.settle(second, "third", True)
        result = finish(paid)
        self.assertEqual(result["sold"], 25)
        self.assertEqual(reconcile(snapshot, 100, (0, 0, 0, 25), result), {
            "start": 99_968_000_000, "markup": 25_000_000, "fees": 4_950_000,
            "change_I": 320_000_000, "change_M": -75_000_000, "nav": 100_183_050_000,
        })
        with self.assertRaises(ValueError):
            reconcile(snapshot, 100, (0, 0, 0, 79), result)

    def test_reconcile_detects_early_sale_credit_even_at_equal_nav(self):
        snapshot, second = bought_m(k=40, submitted=50, filled=50)
        paid = feed.settle(second, "third", True)
        result = finish(paid)
        damaged = deepcopy(result)
        state = damaged["state"]
        state["cash"] += state["due"].pop("sale_M")
        self.assertEqual(prev.nav(state, prev.old.marks(3)), result["final"]["nav"])
        with self.assertRaisesRegex(ValueError, "Сверка кассы"):
            reconcile(snapshot, 0, (0, 0, 0, 50), damaged)

    def test_study_checks_both_group_splits_on_eight_cases(self):
        value = study()
        self.assertEqual(value["changed_sales"], 2)
        self.assertEqual(value["changed_nav"], 6)
        self.assertEqual(value["max_abs_nav_delta"], 22 * 3_000_000 + 15 * 97_000)
        primary = value["primary_control"]
        split = value["primary_split"]
        self.assertEqual(primary, {
            "start": 99_968_000_000, "markup": 0, "fees": 35_250_000,
            "change_I": 320_000_000, "change_M": -192_000_000, "nav": 100_060_750_000,
        })
        self.assertEqual(split, primary | {"change_M": -216_000_000, "nav": 100_036_750_000})
