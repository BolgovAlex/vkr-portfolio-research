"""Авторские проверки общего лимита, прав и отмены обязательного выхода"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r51.results.sol_4.concessions import Trade, collect_trades, effects_at_fee, trade_row
from research.hq_reviews.r51.results.sol_4.inputs import KIT, POSITIONS, RIGHTS, Position, Sources, Stop, read_inputs


def position(model, sid, change, limit, *, active=True, end=110):
    before = max(0, -change)
    return Position(model, sid, sid, active, before, change, before + change, 100, limit, 3 * abs(change) * 100, end)


class ConcessionTests(unittest.TestCase):
    def test_buy_includes_rights_and_first_strict_cent(self):
        trade = Trade(position('H', 'X', 10, 120), 5000, 20)
        result = trade_row(trade, 20)
        self.assertEqual(result['full_minus_old_micro'], 1_047_000)
        self.assertEqual(result['loss_per_cent_micro'], 100_030)
        self.assertEqual(result['first_negative_cent'], 11)
        self.assertEqual(result['first_negative_price_cents'], 111)

    def test_sell_concession_lowers_commission_and_loses_the_right(self):
        trade = Trade(position('H', 'X', -5, 65, end=80), 2000, 35)
        result = trade_row(trade, 20)
        self.assertEqual(result['right_effect_micro'], -10_000)
        self.assertEqual(result['full_minus_old_micro'], 988_500)
        self.assertEqual(result['loss_per_cent_micro'], 49_985)
        self.assertEqual(result['first_negative_cent'], 20)
        self.assertEqual(result['first_negative_price_cents'], 80)
        self.assertEqual(trade_row(trade, 19)['integer_status'], 'OUTSIDE_COMMON_CAP')

    def test_joint_cap_is_minimum_in_the_same_trade_direction(self):
        positions = [position('H', 'X', 4, 110), position('M', 'X', 2, 105), position('B', 'X', -1, 97)]
        by_key = {(p.model, p.security_id): p for p in positions}
        trades, _, caps, prices = collect_trades(by_key, {})
        self.assertEqual(caps, {('X', 'BUY'): 5, ('X', 'SELL'): 3})
        self.assertEqual(prices, {('X', 'BUY'): 100, ('X', 'SELL'): 100})
        self.assertEqual(len(trades), 3)

    def test_common_inactive_sell_cancels_from_full_minus_exit(self):
        inactive = Trade(position('H', 'X', -5, 65, active=False, end=80), 2000, 35)
        active = Trade(position('H', 'Y', -5, 65, end=80), 2000, 35)
        profiles = effects_at_fee([inactive, active], 3)
        old = profiles['FULL_MINUS_OLD']['H']
        exit_ = profiles['FULL_MINUS_EXIT']['H']
        self.assertEqual(set(old['weights']), {inactive.key, active.key})
        self.assertEqual(set(exit_['weights']), {active.key})
        self.assertEqual(old['base_micro'] - exit_['base_micro'], inactive.net_effect_micro(3))
        self.assertEqual(profiles['FULL_MINUS_EXIT']['B-H']['weights'][active.key], -49_985)
        self.assertNotEqual(effects_at_fee([active], 0)['FULL_MINUS_EXIT']['H']['base_micro'], exit_['base_micro'])

    def test_only_admitted_files_and_february_rights_are_read(self):
        read_bytes = Path.read_bytes
        accesses = []
        allowed = {KIT, POSITIONS, RIGHTS}

        def trace(path):
            relative = str(path.relative_to(ROOT))
            self.assertIn(relative, allowed)
            accesses.append(relative)
            return read_bytes(path)

        with patch.object(Path, 'read_bytes', trace):
            sources = Sources(ROOT)
            positions, rates, events = read_inputs(sources)
            with self.assertRaises(Stop):
                sources.table('research/hq_reviews/r51/inputs/unknown.csv', ())
        self.assertEqual(set(accesses), allowed)
        self.assertEqual(len(accesses), len(allowed))
        self.assertEqual((len(positions), len(events), rates['CUSIP.337932107']), (66, 7, 390_000))
        self.assertTrue(all('2020-02-03' < date <= '2020-02-28' for _, date in events))


if __name__ == '__main__':
    unittest.main()
