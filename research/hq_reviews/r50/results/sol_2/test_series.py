"""Авторские проверки риска, разложения NAV и центральных выходов R50."""

from fractions import Fraction
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[5]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r50.results.sol_2 import run, series


def level(step, nav):
    return series.Level(f"d{step}", step, 0, 0, 0, nav, nav)


class ArithmeticTests(unittest.TestCase):
    def test_sample_volatility_and_open_drawdown(self):
        points = [level(i, v) for i, v in enumerate((100, 110, 99))]
        days = tuple(series.movement(a, b, ()) for a, b in zip(points, points[1:]))
        m = series.statistics(points, days)
        self.assertEqual(m.returns, (Fraction(1, 10), Fraction(-1, 10)))
        self.assertEqual(m.variance, Fraction(1, 50))
        self.assertEqual(m.drawdown, Fraction(1, 10))
        self.assertEqual((m.worst.peak.date, m.worst.trough.date, m.worst.recovery), ("d1", "d2", None))
        self.assertEqual(m.worst.underwater, 1)

    def test_equal_highs_and_troughs_use_first_and_equality_recovers(self):
        points = [level(i, v) for i, v in enumerate((100, 100, 90, 90, 100, 95, 105))]
        first, second = series.episodes(points)
        self.assertEqual((first.peak.date, first.trough.date, first.recovery.date), ("d0", "d2", "d4"))
        self.assertEqual(first.underwater, 2)
        self.assertEqual((second.peak.date, second.trough.date, second.recovery.date), ("d4", "d5", "d6"))

    def test_sales_settlement_and_dividend_payment_are_not_profit(self):
        before = series.Level("d0", 0, 500, 300, 200, 2000, 3000)
        after = series.Level("d1", 1, 870, 0, 130, 2000, 3000)
        change = series.movement(before, after, ())
        self.assertEqual((change.proceeds_settled, change.payments), (300, 70))
        self.assertEqual((change.stock, change.rights_grant, change.gain), (0, 0, 0))

    def test_execution_uses_old_holdings_and_counts_fee_once(self):
        before = series.Level("d0", 0, 2_000_000, 0, 100_000, 1_000_000, 3_100_000)
        after = series.Level("d1", 1, 1_519_850, 0, 110_000, 1_700_000, 3_329_850)
        buy = series.Trade(5, 10, 150)
        change = series.movement(before, after, (buy,))
        self.assertEqual((change.turnover, change.stock, change.rights_grant, change.payments, change.fees),
                         (500_000, 200_000, 30_000, 20_000, 150))
        self.assertEqual(change.gain, 229_850)


class PreparedInputsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.levels, cls.trades = series.load(ROOT)
        cls.daily, cls.periods = series.analyze(cls.levels, cls.trades)

    def test_periods_split_transitions_costs_and_exact_factors(self):
        for model in series.MODELS:
            whole, jan, feb = (self.periods[k, model] for k in ("WHOLE", "JAN", "FEB"))
            self.assertEqual((len(whole.returns), len(jan.returns), len(feb.returns)), (40, 21, 19))
            self.assertEqual(jan.end, feb.start)
            self.assertEqual(whole.factor, jan.factor * feb.factor)
            self.assertEqual(whole.turnover, jan.turnover + feb.turnover)
            self.assertEqual(whole.fees, jan.fees + feb.fees)
            self.assertEqual(feb.start.date, "2020-01-31")
        self.assertEqual(sum(event.trade_count for days in self.daily.values() for event in days), 64)

    def test_pair_uses_period_starts_and_orientation(self):
        row = next(r for r in run.pair_rows(self.periods) if (r["period"], r["pair"]) == ("FEB", "B-M"))
        b, m = (self.periods["FEB", model] for model in ("B", "M"))
        self.assertEqual(Fraction(row["growth_difference_ratio"]), b.factor - m.factor)
        self.assertEqual(Fraction(row["log_argument_ratio"]), b.factor / m.factor)
        self.assertEqual(
            sum(int(row[k]) for k in ("stock_difference_micro", "rights_difference_micro", "fee_effect_difference_micro")),
            row["nav_change_difference_micro"],
        )

    def test_first_execution_has_no_price_gain_on_new_lots(self):
        for book in series.MODELS[:-1]:
            day = self.daily[book][0]
            self.assertEqual((day.after.date, day.stock, day.gain), ("2020-01-02", 0, -day.fees))

    def test_svg_and_compact_table_schemas(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "out"
            run.run(ROOT, output)
            self.assertEqual(len((output / "metrics.csv").read_text().splitlines()) - 1, 12)
            self.assertEqual(len((output / "daily.csv").read_text().splitlines()) - 1, 120)
            svg = ET.parse(output / "trajectories.svg")
            ns = "{http://www.w3.org/2000/svg}"
            self.assertEqual(len(svg.findall(f".//{ns}polyline")), 8)
            labels = [node.text for node in svg.findall(f".//{ns}text")]
            self.assertIn("31.01 граница частей", labels)
            self.assertIn("03.02 второе исполнение", labels)
            self.assertIn("Глубина просадки, %", labels)


if __name__ == "__main__":
    unittest.main()
