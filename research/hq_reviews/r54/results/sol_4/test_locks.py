"""Авторские проверки фиксации цены, резерва и итоговой оценки"""

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r54.results.sol_4.locks import analyze_locks


def position(security_id, held, change=0, limit_cents=None, required_exit=False):
    return dict(model='H', security_id=security_id, held=held, change=change,
                limit_cents=limit_cents, required_exit=required_exit)


PACKETS = [
    position('X', 0, change=2, limit_cents=105),
    position('Y', 3, change=-3, limit_cents=95, required_exit=True),
    position('Z', 2),
    position('W', 0),
]
RESERVE = 2 * 105 * 10_003


def cash(initial=20_000_000):
    return {
        'H': {'cash_micro': initial, 'reserve_micro': RESERVE},
        'B': {'cash_micro': initial, 'reserve_micro': 0},
        'M': {'cash_micro': initial, 'reserve_micro': 0},
    }


def tape(first_revision=(106, 100)):
    return {
        tick: dict(zip(('X', 'Y', 'Z'), (100, 100, 100) if tick == 0
                       else (*first_revision, 100) if tick < 19 else (106, 94, 120), strict=True))
        for tick in range(20)
    }


class PriceLocksTests(unittest.TestCase):
    def test_fixed_early_and_late_at_one_valuation(self):
        fields, rows = analyze_locks(PACKETS, cash(), tape())['price_locks.csv']
        self.assertEqual(len(rows), 20 * 3 * 3)
        self.assertEqual(set(rows[0]), set(fields))
        book_day = {row['rule']: row for row in rows if (row['tick'], row['model']) == (1, 'H')}
        fixed, available, latest = (book_day[rule] for rule in ('FIX_0', 'AS_OF_T', 'LATEST_19'))

        self.assertEqual([row['price_tick'] for row in book_day.values()], [0, 1, 19])
        self.assertTrue(all(row['valuation_tick'] == 19 for row in book_day.values()))
        self.assertEqual([row['method'] for row in book_day.values()], ['LOCKED', 'RESTATED', 'RESTATED'])
        self.assertEqual(fixed['turnover_micro'], 5_000_000)
        self.assertEqual(fixed['required_exits_executed'], 1)
        self.assertEqual(fixed['released_buy_reserve_micro'], 100_030)
        self.assertEqual(fixed['cost_vs_initial_mark_micro'], 1_500)
        self.assertEqual(fixed['equity_micro'], 4_520_000)
        self.assertEqual(available['turnover_micro'], 3_000_000)
        self.assertEqual(available['sales_fills'], 1)
        self.assertEqual(available['value_delta_vs_fix0_micro'], -119_400)
        self.assertEqual(latest['sales_refusals'], 1)
        self.assertEqual(latest['required_exits_refused'], 1)
        self.assertEqual(latest['foregone_sales_net_micro'], 2_999_100)
        self.assertEqual(latest['released_buy_reserve_micro'], RESERVE)
        self.assertEqual(latest['cost_vs_initial_mark_micro'], 0)
        self.assertEqual(latest['equity_micro'], 5_220_000)
        self.assertEqual(latest['value_delta_vs_fix0_micro'], -298_500)

    def test_same_limit_touches_charge_cost_but_do_not_change_holdings(self):
        _, rows = analyze_locks(PACKETS, cash(), tape((105, 95)))['price_locks.csv']
        result, = [r for r in rows if (r['tick'], r['model'], r['rule']) == (1, 'H', 'AS_OF_T')]
        self.assertEqual((result['buy_fills'], result['sales_fills']), (1, 1))
        self.assertEqual(result['released_buy_reserve_micro'], 0)
        self.assertEqual(result['cost_vs_initial_mark_micro'], 251_485)
        self.assertEqual(result['foregone_sales_net_micro'], 149_955)
        self.assertEqual(result['equity_delta_vs_fix0_micro'], 0)

    def test_sale_proceeds_cannot_cover_upfront_reserve(self):
        with self.assertRaisesRegex(ValueError, 'Касса и резерв'):
            analyze_locks(PACKETS, cash(RESERVE - 1), tape())


if __name__ == '__main__':
    unittest.main()
