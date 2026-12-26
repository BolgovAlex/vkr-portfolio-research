"""Авторские проверки движения цены и раздельных границ периодов"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r50.results.sol_4.inputs import KIT, PANEL, TRADES, Sources, Stop, read_inputs
from research.hq_reviews.r50.results.sol_4.shortfall import GROUP_AMOUNTS, measure_trade, shortfall_summaries


def trade(quantity, price, *, signal=1000, limit=1020, step=1):
    return {'model': 'H', 'signal': '2019-12-31', 'execution': '2020-01-02', 'security_id': 'X', 'step': step,
            'signed_qty': quantity, 'mark_cents': signal, 'limit_cents': limit, 'price_cents': price,
            'commission_micro': 3 * price * abs(quantity)}


class ShortfallTests(unittest.TestCase):
    def test_buy_reserve_and_adverse_movement(self):
        row = measure_trade(trade(10, 1010))
        self.assertEqual(row['signal_notional_micro'], 100_000_000)
        self.assertEqual(row['execution_notional_micro'], 101_000_000)
        self.assertEqual(row['price_move_micro'], 1_000_000)
        self.assertEqual(row['commission_micro'], 30_300)
        self.assertEqual(row['total_shortfall_micro'], 1_030_300)
        self.assertEqual(row['buy_limit_reserve_micro'], 102_030_600)

    def test_favorable_sale_and_no_cash_reserve(self):
        row = measure_trade(trade(-5, 1020, limit=990))
        self.assertEqual(row['side'], 'SELL')
        self.assertEqual(row['signed_qty'], -5)
        self.assertEqual(row['price_move_micro'], -1_000_000)
        self.assertEqual(row['total_shortfall_micro'], -984_700)
        self.assertEqual((row['limit_notional_micro'], row['buy_limit_reserve_micro']), (49_500_000, 0))

    def test_period_excludes_its_first_close_and_keeps_movement_signs(self):
        rows = [measure_trade(trade(10, 1010, step=21)), measure_trade(trade(-5, 1020, limit=990, step=22))]
        summary = shortfall_summaries(rows)['shortfall_summary.csv'][1]
        grouped = {row['period']: row for row in summary if (row['model'], row['side']) == ('H', 'ALL')}
        self.assertEqual((grouped['JAN']['adverse_fills'], grouped['FEB']['favorable_fills']), (1, 1))
        self.assertEqual((grouped['JAN']['favorable_move_micro'], grouped['FEB']['adverse_move_micro']), (0, 0))
        for name in GROUP_AMOUNTS:
            self.assertEqual(grouped['WHOLE'][name], grouped['JAN'][name] + grouped['FEB'][name])

    def test_only_three_prepared_sources_are_read(self):
        read_bytes = Path.read_bytes
        accesses = []
        allowed = {KIT, PANEL, TRADES}

        def trace(path):
            relative = str(path.relative_to(ROOT))
            self.assertIn(relative, allowed)
            accesses.append(relative)
            return read_bytes(path)

        with patch.object(Path, 'read_bytes', trace):
            sources = Sources(ROOT)
            panel, trades = read_inputs(sources)
            with self.assertRaises(Stop):
                sources.table('research/hq_reviews/r50/inputs/unknown.csv', ())
        self.assertEqual(set(accesses), allowed)
        self.assertEqual(len(accesses), len(allowed))
        self.assertEqual(sum(len(book) for book in panel.values()), 123)
        self.assertEqual(len(trades), 64)
        self.assertEqual({row['step'] for row in trades}, {1, 22})


if __name__ == '__main__':
    unittest.main()
