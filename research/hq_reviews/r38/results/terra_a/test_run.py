"""Изолированные проверки сборки R38 и отказа при поврежденных входах"""

import copy
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader
import pairwise
import run


def make_book(model, nav, positions):
    return {'model': model, 'nav_cents': Fraction(nav), 'positions': positions}


def pos(sid, q, mark, limit):
    return {'security_id': sid, 'symbol': sid, 'Q': q, 'S': mark, 'L': limit}


def references():
    return {(model, scenario, criterion): {'min_cents': 0, 'max_failure_cents': 10**12 - 1,
                                          'guarantee_cents': 10**12}
            for model in ('H', 'B', 'M') for scenario in run.SCENARIOS for criterion in ('BOOK', 'PERSONAL')}


class RunTests(unittest.TestCase):
    def setUp(self):
        self.books = {
            'H': make_book('H', 100005, [pos('X', 2, 10000, 9990), pos('Y', 1, 20000, 19990)]),
            'B': make_book('B', 100000, [pos('X', 1, 10000, 9990), pos('Y', 2, 20000, 19990)]),
            'M': make_book('M', 99999, [pos('X', 1, 10000, 9990)]),
        }
        self.refs = references()

    def test_synthetic_build_all_scenarios_and_reconstructed_vectors(self):
        rows, vectors = run.evaluate(self.books, self.refs)
        self.assertEqual(len(rows), 36)
        self.assertEqual(len({(r['pair'], r['scenario'], r['mode'], r['cap']) for r in rows}), 36)
        self.assertTrue(all(r['status'] == 'OK' for r in rows))
        self.assertTrue(all(r['actual_depth'] == r['execution'] == r['slippage'] == 'UNKNOWN' for r in rows))
        self.assertTrue(all(r['authorization'] == 'NOT_GRANTED' for r in rows))
        self.assertGreater(len(vectors), 0)
        for row in rows:
            lo, hi = Fraction(row['min_delta_usd_exact']), Fraction(row['max_delta_usd_exact'])
            self.assertLessEqual(lo, hi)
            self.assertEqual(row['negative_possible'], str(lo < 0).upper())
            self.assertEqual(row['positive_possible'], str(hi > 0).upper())
            self.assertEqual(row['both_strict_signs_possible'], str(lo < 0 < hi).upper())
        for row in vectors:
            self.assertEqual(Fraction(row['delta_adjustment_usd_exact']),
                             Fraction(row['loss_b_usd_exact']) - Fraction(row['loss_a_usd_exact']))

    def test_infeasible_cap_is_not_reported_as_a_zero_or_bound(self):
        books = {m: make_book(m, 100000, [pos('X', 1, 100, 90)]) for m in ('H', 'B', 'M')}
        rows, _ = run.evaluate(books, self.refs)
        failed = [r for r in rows if r['scenario'] == 'BELOW' and r['cap'] == 'TRUE']
        self.assertEqual(len(failed), 6)
        self.assertTrue(all(r['status'] == 'NO_FEASIBLE' and r['zero_status'] == 'NOT_DEFINED'
                            and r['min_delta_usd_exact'] == '' and r['max_delta_usd_exact'] == '' for r in failed))

    def test_unknown_does_not_turn_into_nonattainment(self):
        a, b = (loader.price_book(self.books[m], 'AT') for m in ('H', 'B'))
        result = pairwise.analyze(a, b, 'COMMON', True)
        result.update(status='UNKNOWN', reason='RESOURCE_LIMIT', zero_status='NOT_DEFINED')
        with patch.object(pairwise, 'analyze', return_value=result):
            rows, vectors = run.evaluate(self.books, self.refs)
        self.assertEqual(len(rows), 36)
        self.assertEqual(vectors, [])
        self.assertTrue(all(r['status'] == 'UNKNOWN' and r['zero_status'] == 'NOT_DEFINED'
                            and r['min_delta_usd_exact'] == '' and r['negative_possible'] == '' for r in rows))

    def test_independent_witness_verification_rejects_tampering(self):
        a, b = (loader.price_book(self.books[m], 'AT') for m in ('H', 'B'))
        result = pairwise.analyze(a, b, 'COMMON', True)
        witness = result['min_witness']
        rows = run.witness_rows(a, b, 'COMMON', True, witness, 'MIN', 'AT', self.refs)
        self.assertEqual(len(rows), 2)
        invalid = copy.deepcopy(witness)
        invalid['per_security']['X']['loss_a_cents'] += 1
        with self.assertRaisesRegex(ValueError, 'per-security'):
            run.witness_rows(a, b, 'COMMON', True, invalid, 'MIN', 'AT', self.refs)
        invalid = copy.deepcopy(witness)
        invalid['depth']['X'] = -1
        with self.assertRaisesRegex(ValueError, 'common depth'):
            run.witness_rows(a, b, 'COMMON', True, invalid, 'MIN', 'AT', self.refs)
        bad_refs = copy.deepcopy(self.refs)
        bad_refs[('H', 'AT', 'BOOK')]['min_cents'] = 10**12
        with self.assertRaisesRegex(ValueError, 'R37 threshold'):
            run.witness_rows(a, b, 'COMMON', True, witness, 'MIN', 'AT', bad_refs)

    def test_stop_is_published_without_partial_claims(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'out'
            with patch.object(loader, 'read_inputs', side_effect=loader.Stop('test SHA mismatch', key={'path': 'fake'})):
                self.assertEqual(run.main(Path(temp), out), 2)
            status = json.loads((out / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['actual_depth'], 'UNKNOWN')
            self.assertEqual(status['FE'], 'STOP')
            self.assertEqual(status['authorization'], '72_NOT_GRANTED')
            self.assertEqual({key: status[key] for key in run.CONTEXT}, run.CONTEXT)
            self.assertEqual({p.name for p in out.iterdir()}, {'status.json'})
            with self.assertRaises(FileExistsError):
                run.main(Path(temp), out)

    def test_missing_real_input_preserves_all_restrictions(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'out'
            self.assertEqual(run.main(Path(temp), out), 2)
            status = json.loads((out / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['key']['path'], loader.LIMITS)
            self.assertEqual({key: status[key] for key in run.CONTEXT}, run.CONTEXT)
            self.assertEqual({p.name for p in out.iterdir()}, {'status.json'})

    def test_rounded_output_does_not_change_exact_fraction(self):
        self.assertEqual(run.usd_exact(Fraction(1, 3)), '1/300')
        self.assertEqual(run.usd_rounded(Fraction(1, 3)), '0.003333')
        self.assertEqual(run.usd_exact(Fraction(-5, 2)), '-1/40')


if __name__ == '__main__':
    unittest.main()
