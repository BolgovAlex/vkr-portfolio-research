import unittest
from collections import defaultdict
from datetime import date

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.identity import IdentityBridge, Move


BEFORE = date(2020, 1, 2)
MOVE = date(2020, 1, 3)
AFTER = date(2020, 1, 6)
BRIDGE = IdentityBridge([Move('Example', 'old', 'successor', MOVE)])


def marks(rows):
    index = pd.MultiIndex.from_tuples([(pd.Timestamp(day), issue) for day, issue, _ in rows],
                                     names=['date', 'security_id'])
    return pd.DataFrame({'nominal_close_candidate_usd': [quote for _, _, quote in rows]}, index=index)


class IdentityBridgeTest(unittest.TestCase):
    def test_open_position_transfers_instead_of_counting_two_positions(self):
        tape = marks([(BEFORE, 'old', 12), (MOVE, 'successor', 13), (AFTER, 'successor', 14)])
        trade = {(BEFORE, 'old')}
        layer = coverage.layer_of(tape, {}, trade, trade, set(), BRIDGE)
        gaps = defaultdict(set)
        result = coverage.inspect([BEFORE, MOVE, AFTER], {BEFORE: {'old'}}, layer, {BEFORE: AFTER},
                                  gaps, identity=BRIDGE)
        self.assertEqual(result['counts']['entry_count'], 1)
        self.assertEqual(result['counts']['possible_hold_close_checks'], 2)
        self.assertEqual(result['distinct_potential_holdings'], 1)
        self.assertEqual(result['counts']['possible_hold_missing_mark'], 0)
        self.assertEqual(result['counts']['possible_off_roster_checks'], 0)

    def test_halt_beats_existing_volume_under_the_other_key(self):
        tape = marks([(MOVE, 'successor', 13)])
        trade = {(MOVE, 'old')}
        layer = coverage.layer_of(tape, {}, trade, trade, {(MOVE, 'successor')}, BRIDGE)
        self.assertEqual(layer.buy_eligible, {})
        self.assertEqual(layer.sell_eligible, {})
        self.assertEqual(layer.can_block, {MOVE: {'successor'}})

    def test_overlapping_prices_must_agree_before_mapping(self):
        tape = marks([(MOVE, 'old', 12), (MOVE, 'successor', 13)])
        with self.assertRaises(AssertionError):
            BRIDGE.check_inputs(tape, {}, {})

    def test_successor_without_a_native_series_is_supported_only_for_valuation(self):
        tape = marks([(BEFORE, 'old', 12), (MOVE, 'old', None)])
        valuation = {MOVE: {'successor'}}
        proof = BRIDGE.check_inputs(tape, {}, {}, valuation)
        self.assertTrue(proof['Example']['successor_supported_only_by_valuation'])
        self.assertEqual(BRIDGE.apply_at_open(MOVE, {'old'}), {'successor'})
        with self.assertRaises(AssertionError):
            BRIDGE.check_inputs(tape, {}, {})
        with self.assertRaises(AssertionError):
            BRIDGE.check_inputs(tape, {}, {}, valuation, {(MOVE, 'old')})
        with self.assertRaises(AssertionError):
            BRIDGE.check_inputs(tape, {}, {AFTER: {'successor'}}, valuation)


if __name__ == '__main__':
    unittest.main()
