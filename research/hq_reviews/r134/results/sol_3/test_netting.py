import sys
import unittest
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r134.results.sol_3.api import PAIRS, annual_relative_bp, leg, netting, wealth
from r134.results.sol_3.audit import accepted_controls, collect, groups, safe_group


RATE = F("0.0003")


def plan(nav, c, x, e=0, fee=RATE):
    a, b = tuple(F(str(v)) for v in c), tuple(F(str(v)) for v in x)
    exit_share = F(str(e))
    turnover = exit_share + sum(abs(v - u) for u, v in zip(a, b, strict=True))
    return dict(nav=nav, c=a, x=b, e=exit_share, turnover=turnover, fee=turnover * fee)


class ProofTests(unittest.TestCase):
    def test_equal_opposite_orders_save_both_sides_and_exact_cash(self):
        a = leg(("Z",), plan(1000, (0,), ("0.1",)), RATE)
        b = leg(("Z",), plan(1000, ("0.1",), (0,)), RATE)
        joint = netting(a, b, F(1, 2), RATE)
        self.assertEqual((joint.deltas, joint.gross, joint.net, joint.crossed), ((0,), 100, 0, 50))
        self.assertEqual(joint.saving, F("0.03"))
        self.assertEqual(joint.cash_combined, joint.cash_separate + joint.saving)
        self.assertEqual(joint.cash_combined, joint.cash_before)

    def test_partial_match_unlinked_exit_and_no_reweighting(self):
        a = leg(("Z",), plan(2000, (0,), ("0.1",), e="0.05"), RATE)
        b = leg(("Z",), plan(1000, ("0.1",), (0,)), RATE)
        joint = netting(a, b, F(9, 10), RATE)
        self.assertEqual(joint.exit_usd, 90)
        self.assertEqual(joint.deltas, (170,))
        self.assertEqual((joint.gross, joint.net), (280, 260))
        self.assertEqual(joint.saving, F("0.006"))
        # При общей цене 10 USD две части меняют позиции на 18 и -1 акцию
        self.assertEqual(joint.deltas[0] / 10, 17)

    def test_one_way_and_zero_cost(self):
        a = leg(("Z",), plan(1000, (0,), ("0.1",)), RATE)
        b = leg(("Z",), plan(1000, (0,), ("0.2",)), RATE)
        one_way = netting(a, b, F(1, 2), RATE)
        self.assertEqual(one_way.gross, one_way.net)
        self.assertEqual(one_way.saving, 0)
        free_buy = leg(("Z",), plan(1000, (0,), ("0.1",), fee=0), F(0))
        free_sell = leg(("Z",), plan(1000, ("0.1",), (0,), fee=0), F(0))
        matched = netting(free_buy, free_sell, F(1, 2), F(0))
        self.assertEqual(matched.crossed, 50)
        self.assertEqual(matched.saving, 0)
        cash = leg((), plan(1000, (), ()), RATE)
        self.assertEqual(netting(cash, cash, F(1, 2), RATE).net, 0)

    def test_tiny_positive_order_and_invalid_funding(self):
        tiny = F(1, 10**20)
        a = leg(("Z",), plan(1000, (0,), (tiny,)), RATE)
        b = leg(("Z",), plan(1000, (tiny,), (0,)), RATE)
        self.assertGreater(netting(a, b, F(1, 2), RATE).saving, 0)
        with self.assertRaisesRegex(ValueError, "SAVED_TURNOVER_MISMATCH"):
            leg(("Z",), plan(1000, (0,), ("0.1",)) | {"turnover": 0}, RATE)
        with self.assertRaisesRegex(ValueError, "INDIVIDUAL_CASH_NEGATIVE"):
            leg(("Z",), plan(1000, (0,), (1,)), RATE)

    def test_price_and_settlement_counterexamples(self):
        # Нулевой приказ в USD теряет четверть акции при различных ценах
        self.assertEqual(F(100, 100) - F(100, 80), F(-1, 4))
        # Видимый остаток после обеих дат нулевой, на первой дате есть дефицит
        self.assertEqual(0 - 60 + 60, 0)
        self.assertLess(0 - 60, 0)

    def test_wealth_bound_tie_and_positive_best_only_after_threshold(self):
        lower = wealth(F(200000), F(0), F(1, 2), F(0))
        self.assertEqual(lower["combined"] / lower["first"], F(1, 2))
        weak = wealth(F(200000), F(100000), F(1, 2), F(100))
        self.assertEqual((weak["combined"], weak["saving_to_tie_best"], weak["excess_over_best"]),
                         (150100, 50000, -49900))
        tie = wealth(F(200000), F(100000), F(1, 2), F(50000))
        self.assertEqual(tie["excess_over_best"], 0)
        self.assertGreater(wealth(F(200000), F(100000), F(1, 2), F(50001))["excess_over_best"], 0)
        self.assertEqual(annual_relative_bp(F(1, 4), 24), -5000)


def _sample():
    d1, d2, end = "2019-05-31", "2019-06-28", "2019-07-31"
    first = dict(job=dict(day=d1, end=d2, ready=True, keys=("Z",)), books={
        "H": plan(100000, (0,), ("0.1",)), "B": plan(100000, ("0.1",), (0,)),
        "M": plan(100000, (0,), ("0.1",)),
    })
    second = dict(job=dict(day=d2, end=end, ready=False, keys=()), books={
        "H": plan(110000, (), ()), "B": plan(90000, (), ()), "M": plan(105000, (), ()),
    })
    return (d1, d2), end, (first, second)


class ArchiveTests(unittest.TestCase):
    def test_gate_scope_and_causality(self):
        days, end, samples = _sample()
        original = deepcopy(samples)
        seen = []

        def watch(*items):
            res = netting(*items)
            seen.append(res)
            return res

        def upstream():
            yield samples[0]
            self.assertEqual(len(seen), 3)
            yield samples[1]

        with patch("r134.results.sol_3.audit.netting", side_effect=watch):
            data, errors, scope = collect(upstream(), days, end, days[1], RATE)
        self.assertEqual(samples, original)
        self.assertEqual(scope, dict(signals=2, ready=1, strict_signals=1, strict_ready=1, evaluated=1))
        self.assertEqual(errors, [])
        self.assertEqual(data[0]["close"]["H"], 110000)
        self.assertEqual(data[1]["close"], {})

    def test_invalid_book_stops_only_dependent_pairs(self):
        days, end, samples = _sample()
        samples[0]["books"]["B"]["fee"] = F(0)
        rows, errors, scope = collect(iter(samples), days, end, days[1], RATE)
        self.assertEqual(set(rows[0]["pairs"]), {"H/M"})
        self.assertEqual(len(rows[1]["pairs"]), 3)
        self.assertEqual((errors[0]["reason"], scope["evaluated"]), ("SAVED_FEE_MISMATCH", 0))

    def test_control_closes_last_row_from_published_summary_after_signals(self):
        days, end, samples = _sample()
        rows, _, _ = collect(iter(samples), days, end, days[1], RATE)
        final = {"H": 112000, "B": 91100, "M": 111000}
        reference = {}
        for horizon, edge, n, navs in (("strict", days[1], 1, rows[0]["close"]), ("flat", end, 2, final)):
            reference[horizon] = dict(books={
                b: dict(nav=nav, last=edge, months=n, fees=sum(row["own"][b].fee_usd for row in rows[:n]))
                for b, nav in navs.items()
            })
        checks, errors, residual = accepted_controls(rows, reference, days[1], end)
        self.assertEqual(errors, [])
        self.assertEqual(residual, 0)
        self.assertTrue(all(c == "MATCH" for values in checks.values() for c in values.values()))
        self.assertEqual(rows[-1]["close"], final)

    def test_sparse_monetary_year_merges_without_crossing_the_horizon(self):
        a = leg(("Z",), plan(1000, (0,), ("0.1",)), RATE)
        b = leg(("Z",), plan(1000, ("0.1",), (0,)), RATE)
        values = {f"{x}/{y}": netting(a, b, w, RATE) for x, y, w in PAIRS}

        def months(year, n, strict=True):
            return [dict(end=f"{year}-{i:02d}-28", ready=True, strict=strict, pairs=values)
                    for i in range(1, n + 1)]

        early = months(1997, 2)
        thick = months(1998, 8)
        late = months(1999, 2, strict=False)
        self.assertFalse(safe_group(early))
        self.assertTrue(safe_group(thick))
        self.assertEqual(groups(early + thick + late), [early + thick, late])
        self.assertFalse(safe_group(late))


if __name__ == "__main__":
    unittest.main()
