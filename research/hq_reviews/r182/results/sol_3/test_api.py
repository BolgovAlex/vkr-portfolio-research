"""Авторские проверки порога, неизвестного бюджета и допуска публикации"""

from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r182 import feed
from r182.results.sol_3.api import _outward, cash, study


def example(*, nav, assigned, missing, rounding, nominal, fee, reserve, missing_count, zero, positive):
    values = dict(nav=nav, assigned=assigned, missing=missing, rounding=rounding,
                  nominal=nominal, commission=fee, reserve=reserve)
    mean = {key: D(value) for key, value in values.items()}
    pct = dict(
        cash_of_nav=100 * (mean["nav"] - mean["assigned"]) / mean["nav"],
        reserve_of_nav=100 * mean["reserve"] / mean["nav"],
    )
    counts = dict(missing=missing_count, zero=zero, positive=positive)
    scope = feed.Scope("ALL", 1, counts, pct, mean)
    return feed.Book("H", {}, {"ALL": scope})


class CashTests(unittest.TestCase):
    def test_published_scopes_all_have_positive_reserve_change(self):
        b = study()["books"]
        self.assertEqual(list(b), list(feed.BOOKS))
        for scopes in b.values():
            self.assertEqual(list(scopes), list(feed.SCOPES))
            self.assertEqual([scope["n"] for scope in scopes.values()], [137, 108, 29])
            for scope in scopes.values():
                change = scope["change"]
                self.assertEqual(change["direction"], "UP")
                self.assertGreater(D(change["interval_usd"][0]), 0)
                self.assertGreater(D(scope["break_even"]["interval_bp"][0]), D(3))
        strict_b = b["B"]["STRICT"]
        self.assertEqual(strict_b["missing_usd"], "13686.682797")
        self.assertEqual(strict_b["unknown_as_free"]["overstatement_usd"], strict_b["missing_usd"])
        self.assertEqual(strict_b["reserve_usd"], "20185.530745")
        self.assertEqual(b["H"]["STRICT"]["change"]["from_means_usd"], "115.351014")

    def test_zero_nominal_with_and_without_rounding(self):
        missing_only = example(
            nav=1000, assigned=700, missing=700, rounding=0, nominal=0, fee=0,
            reserve=300, missing_count=1, zero=0, positive=0,
        )
        r = cash(missing_only, "ALL")
        self.assertEqual(r["cash_usd"], "30000.000000")
        self.assertEqual(r["reserve_usd"], "30000.000000")
        self.assertEqual(r["unknown_as_free"]["false_reserve_usd"], "100000.000000")
        self.assertEqual((r["break_even"]["status"], r["break_even"]["rate_bp"]), ("ALL", None))
        self.assertEqual(r["change"]["interval_usd"], ["0.000000", "0.000000"])

        known_zero_qty = example(
            nav=1000, assigned=500, missing=200, rounding=300, nominal=0, fee=0,
            reserve=800, missing_count=1, zero=1, positive=0,
        )
        self.assertEqual(cash(known_zero_qty, "ALL")["break_even"]["status"], "NONE")

        scope = missing_only.scopes["ALL"]
        rounded_nominal = replace(scope, counts=dict(scope.counts, positive=1))
        uncertain = cash(replace(missing_only, scopes={"ALL": rounded_nominal}), "ALL")
        self.assertEqual(uncertain["break_even"]["status"], "UNKNOWN")
        self.assertIsNone(uncertain["break_even"]["interval_bp"][1])

    def test_rounded_equality_does_not_prove_a_direction(self):
        b = example(
            nav=2000, assigned="1000.30", missing=0, rounding="0.30", nominal=1000,
            fee="0.30", reserve="999.70", missing_count=0, zero=0, positive=1,
        )
        res = cash(b, "ALL")
        self.assertEqual(res["break_even"]["rate_bp"], "3.000000")
        self.assertEqual(res["break_even"]["distance_from_3_bp"], "0.000000")
        self.assertEqual(res["change"]["direction"], "UNKNOWN")
        self.assertEqual(_outward(-Q(1, 3), Q(1, 3)), ["-0.333334", "0.333334"])

    def test_incompatible_published_reserve_stops(self):
        b = feed.book("H")
        scope = b.scopes["ALL"]
        changed = replace(scope, mean=dict(scope.mean, reserve=scope.mean["reserve"] + D(10)))
        with self.assertRaises(ValueError):
            cash(replace(b, scopes=dict(b.scopes, ALL=changed)), "ALL")


if __name__ == "__main__":
    unittest.main()
