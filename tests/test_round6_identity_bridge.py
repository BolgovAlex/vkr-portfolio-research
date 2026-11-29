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


class ValuationOnlyIdentityTest(unittest.TestCase):
    def test_legacy_rows_require_exact_archive_and_do_not_create_trading_rights(self):
        import hashlib
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'archive.csv'
            path.write_text('date,close_usd\n2020-01-03,13.00\n')
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            bridge = IdentityBridge([Move('Example', 'old', 'successor', MOVE, 'valuation_only',
                                          path, sha, 'https://example.org/proof')])
            tape = marks([(BEFORE, 'old', 12), (MOVE, 'old', 13)])
            trade = {(BEFORE, 'old'), (MOVE, 'old')}
            self.assertEqual(bridge.check_inputs(tape, {}, {}, {MOVE: {'successor'}}, trade)
                             ['Example']['legacy_archive_checked_rows'], 1)
            layer = coverage.layer_of(tape, {}, trade, trade, set(), bridge)
            self.assertEqual(layer.marks.get(MOVE), set())
            self.assertNotIn(MOVE, layer.buy_eligible)
            self.assertNotIn(MOVE, layer.sell_eligible)
            self.assertEqual(layer.buy_eligible[BEFORE], {'old'})
            self.assertEqual(bridge.day_sets({MOVE: {'old'}}), {MOVE: {'successor'}})
            observed = coverage.inspect([BEFORE, MOVE, AFTER], {BEFORE: {'old'}}, layer, {BEFORE: AFTER},
                                        defaultdict(set), {MOVE: {'successor'}}, bridge,
                                        ({MOVE, AFTER}, 'successor'))['possible_hold_before_open']
            self.assertEqual(observed, {str(MOVE): True, str(AFTER): True})
            with self.assertRaises(AssertionError):
                bridge.check_inputs(marks([(MOVE, 'old', 13.01)]), {}, {}, {MOVE: {'successor'}}, trade)
            with self.assertRaises(AssertionError):
                bridge.check_inputs(tape, {}, {}, {}, trade)
            with self.assertRaises(AssertionError):
                bridge.check_inputs(marks([(MOVE, 'old', 13), (AFTER, 'old', 14)]), {}, {},
                                    {MOVE: {'successor'}}, trade)
            with self.assertRaises(AssertionError):
                bridge.check_inputs(marks([(MOVE, 'old', 13), (MOVE, 'successor', 13)]), {}, {},
                                    {MOVE: {'successor'}}, trade)
            no_proof = IdentityBridge([Move('Example', 'old', 'successor', MOVE, 'valuation_only', path, sha)])
            with self.assertRaises(AssertionError):
                no_proof.check_inputs(tape, {}, {}, {MOVE: {'successor'}}, trade)
            path.write_text('date,close_usd\n2020-01-03,13.01\n')
            with self.assertRaises(AssertionError):
                bridge.check_inputs(tape, {}, {}, {MOVE: {'successor'}}, trade)


if __name__ == '__main__':
    unittest.main()
