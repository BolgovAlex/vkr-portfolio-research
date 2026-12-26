"""Авторские проверки изоляции расчета количества, NAV и парных границ."""

from fractions import Fraction
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r48.results.sol_2 import run
from research.hq_reviews.r48.results.sol_2.sizing import (
    ALLOCATE, BUYS, HEADROOM, INPUTS, MASK_COUNT, SHOCKS, Inputs, micro, sizes,
)
from research.hq_reviews.r48.results.sol_2.valuation import Risk, valuation


class BudgetOnly(Inputs):
    def read(self, path):
        if path not in (ALLOCATE, BUYS, HEADROOM, SHOCKS, f"{INPUTS}/kit.csv", f"{INPUTS}/handoff.sha256"):
            raise AssertionError(f"valuation accessible while sizing: {path}")
        return super().read(path)


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Inputs(ROOT)
        cls.sizing = sizes(source, (0, 1, 16, MASK_COUNT - 1))
        cls.books = valuation(source, cls.sizing)

    def test_sizing_before_opening_evaluation(self):
        sized = sizes(BudgetOnly(ROOT), (0, MASK_COUNT - 1))
        packet = sized.orders["H"]
        first = sized.selected["H", "PLAN", "FLOOR"][0]
        self.assertEqual(first.quantities, tuple(q for _, q, _ in packet))
        self.assertEqual(first.leftover, micro("362.551588"))
        for rule in ("FLOOR", "REMAINDER"):
            self.assertGreaterEqual(sized.selected["H", "DELAY_ALL", rule][-1].leftover, 0)
            self.assertLess(sum(sized.selected["H", "PLAN", rule][-1].quantities), sum(first.quantities))

    def test_nav_and_turnover_from_fixed_demand_and_selected_buy(self):
        index = 3
        book = self.books["H"]
        original = book.archive[-1]
        orders = self.sizing.orders["H"]
        saved = self.sizing.selected["H", "PLAN", "REMAINDER"][index]
        cut_cents = sum((q - n) * px for (_, q, _), n, px in zip(orders, saved.quantities, book.buy_prices))
        price_cents = self.sizing.extra_cents["H"][index]
        valuation_result = run.evaluate(self.sizing, self.books, index, "H", "PLAN", "REMAINDER")
        row = valuation_result.day
        self.assertEqual(row.cash, original.cash - price_cents * 10003 + cut_cents * 10003)
        self.assertEqual(row.equity, original.equity - cut_cents * 10000)
        self.assertEqual(row.sales_due, original.sales_due)
        self.assertEqual(row.rights, original.rights)
        self.assertEqual(row.nav, original.nav - price_cents * 10003 + cut_cents * 3)
        self.assertEqual(
            valuation_result.turnover,
            self.sizing.initial_gross["H"] + book.second_gross + (price_cents - cut_cents) * 10000,
        )

    def test_delay_without_quantity_change_redistributes_cash_and_rights(self):
        plan = run.evaluate(self.sizing, self.books, 0, "M", "PLAN", "FLOOR")
        delay = run.evaluate(self.sizing, self.books, 0, "M", "DELAY_ALL", "FLOOR")
        self.assertEqual((plan.cut.shares, delay.cut.shares), (0, 0))
        self.assertEqual(plan.day.nav, delay.day.nav)
        self.assertEqual(plan.day.cash - delay.day.cash, micro("100.43"))
        self.assertEqual(delay.day.rights - plan.day.rights, micro("100.43"))

    def test_drawdown_initial_peak_and_exact_limit_equality(self):
        risk = Risk()
        for i, value in enumerate((100000, 90000, 110000, 100000, 99000)):
            nav = micro(value)
            excess = int(i == 1)
            risk = risk.advance(i, nav, nav * 4 // 5 + excess, nav // 10 + excess, "CUSIP.TEST")
        self.assertEqual(Fraction(risk.loss, risk.denominator), Fraction(1, 10))
        self.assertEqual((risk.top, risk.bottom), (0, 1))
        self.assertEqual((risk.violations80, risk.violations10), (2, 2))

    def test_strict_reverse_and_tie_have_different_witnesses(self):
        pair = run.PairStats(1, run.Extrema())
        for mask, value in ((0, 1), (1, 0), (3, -1), (8, -1), (2, -2)):
            pair.add(value, mask)
        self.assertEqual((pair.flips, pair.ties, pair.flip_mask, pair.tie_mask), (3, 1, 2, 1))
        self.assertEqual((pair.bounds.minimum, pair.bounds.minimum_mask), (-2, 2))

    def test_pair_bounds_use_identical_masks_and_witness_reconstructs_path(self):
        result = run.scan(self.sizing, self.books)
        stats = result.pairs["H-M", "PLAN", "REMAINDER", "nav"]
        values = {}
        for offset, mask in enumerate(self.sizing.masks):
            h, m = [
                run.evaluate(self.sizing, self.books, offset, model, "PLAN", "REMAINDER")
                for model in ("H", "M")
            ]
            values[mask] = h.day.nav - m.day.nav
        self.assertEqual(stats.bounds.minimum, min(values.values()))
        self.assertEqual(stats.bounds.maximum, max(values.values()))
        self.assertEqual(values[stats.bounds.minimum_mask], stats.bounds.minimum)
        self.assertEqual(values[stats.bounds.maximum_mask], stats.bounds.maximum)
        path, orders, case = run.trace(self.sizing, self.books, "H", "PLAN", "REMAINDER", stats.bounds.minimum_mask)
        self.assertEqual((len(path), path[0]["nav_usd"], path[-1]["nav_usd"]), (23, "100000", run.usd(case.day.nav)))
        self.assertEqual(sum(r["removed"] for r in orders), case.cut.shares)
        peak = Fraction(path[0]["nav_usd"])
        drawdown = Fraction(0)
        for row in path[1:]:
            nav = Fraction(row["nav_usd"])
            drawdown = max(drawdown, (peak - nav) / peak)
            peak = max(peak, nav)
        self.assertEqual(drawdown, Fraction(case.risk.loss, case.risk.denominator))

    def test_write_compact_tables(self):
        tables = run._tables(self.sizing, self.books, run.scan(self.sizing, self.books))
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "summary"
            run._write(output, tables)
            self.assertEqual(len((output / "endpoints.csv").read_text().splitlines()) - 1, 24)
            self.assertEqual(len((output / "output.sha256").read_text().splitlines()), 6)


if __name__ == "__main__":
    unittest.main()
