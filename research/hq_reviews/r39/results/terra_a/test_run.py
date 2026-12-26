"""Изолированные проверки интерфейса и статусов R39"""

import copy
import csv
import io
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import depth
import run
import source


class RunTests(unittest.TestCase):
    def setUp(self):
        self.before = {}
        self.rows = []
        for model in source.MODELS:
            for sid, held, active, mark, change in (('X', 0, True, 1000, 1), ('Y', 2, False, 1000, -2),
                                                     ('Z', 3, True, 1000, 0), ('W', 1, True, 2000, 0)):
                key = (model, source.SIGNAL, sid)
                self.before[key] = {'model': model, 'signal': source.SIGNAL, 'security_id': sid,
                                    'active': active, 'held': held, 'mark': mark}
                self.rows.append({'model': model, 'signal': source.SIGNAL, 'security_id': sid,
                                  'cash_limited_signed': str(change)})

    def calculate(self, rows):
        with patch.object(source, 'load_context', return_value=(self.before, Fraction(9997, 10000))):
            return run.calculate(Path('/synthetic'), rows)

    def test_evaluate_returns_same_nine_summaries_and_accepts_arbitrary_rows(self):
        expected, details, witnesses, _ = self.calculate(self.rows)
        with patch.object(source, 'load_context', return_value=(self.before, Fraction(9997, 10000))):
            self.assertEqual(expected, run.evaluate(Path('/synthetic'), list(reversed(self.rows))))
        self.assertEqual(len(expected), 9)
        stream = io.StringIO(newline='')
        writer = csv.DictWriter(stream, fieldnames=run.SUMMARY_FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(expected)
        stream.seek(0)
        self.assertEqual(expected, list(csv.DictReader(stream)))
        self.assertEqual(len(details), 12)
        self.assertEqual(sum(r['side'] == 'ZERO' for r in details), 6)
        self.assertTrue(all(r['package'] == 'INPUT_ROWS' and r['actual_depth'] == 'UNKNOWN' for r in expected))
        self.assertGreater(len(witnesses), 0)
        changed = copy.deepcopy(self.rows)
        changed[0]['cash_limited_signed'] = '3'
        changed_result, changed_details, _, _ = self.calculate(changed)
        self.assertNotEqual(expected[0]['turnover_usd'], changed_result[0]['turnover_usd'])
        self.assertEqual(next(row['cash_limited_signed'] for row in changed_details if row['model'] == 'H' and row['security_id'] == 'X'), 3)

    def test_saved_control_interface_is_order_independent_and_reads_only_two_sources(self):
        root = Path(__file__).resolve().parents[5]
        trial = source.csv_rows(source.Locked(root).read(source.TRIAL), source.TRIAL_FIELDS)
        with (root / 'research/hq_reviews/r39/results/terra_a/output/summary.csv').open(newline='', encoding='utf-8') as stream:
            saved = list(csv.DictReader(stream))
        opened = []
        original = source.Locked.read

        def audited(locked, path):
            opened.append(path)
            return original(locked, path)

        with patch.object(source.Locked, 'read', new=audited):
            result = run.evaluate(root, list(reversed(trial)))
        self.assertEqual(opened, [source.POSITIONS, source.R38])
        self.assertEqual(result, saved)

    def test_complete_package_with_double_buy_quantities(self):
        root = Path(__file__).resolve().parents[5]
        trial = source.csv_rows(source.Locked(root).read(source.TRIAL), source.TRIAL_FIELDS)
        changed = copy.deepcopy(trial)
        for row in changed:
            if int(row['cash_limited_signed']) > 0:
                row['cash_limited_signed'] = '2'
        result = {(row['model'], row['side']): row for row in run.evaluate(root, changed)}
        expected = {
            'H': ('27755.02', '27198.54', '27199.77', '27199.78'),
            'B': ('17657.02', '17303.74', '17303.76', '17303.79'),
            'M': ('27187.25', '26642.35', '26643.40', '26643.41'),
        }
        for model, bounds in expected.items():
            row = result[(model, 'ALL')]
            self.assertEqual(row['status'], 'OK')
            self.assertEqual(tuple(row[k] for k in ('turnover_usd', 'minimum_usd', 'max_failure_usd', 'guarantee_usd')), bounds)
            self.assertEqual(row['ambiguity_status'], 'FOUND')
            self.assertEqual(row['actual_depth'], 'UNKNOWN')

    def test_empty_groups_and_bad_packages(self):
        rows = copy.deepcopy(self.rows)
        for row in rows:
            if row['security_id'] == 'X':
                row['cash_limited_signed'] = '0'
        summaries, _, _, _ = self.calculate(rows)
        buys = [r for r in summaries if r['side'] == 'BUY']
        self.assertTrue(all(r['status'] == r['criterion_status'] == 'NOT_APPLICABLE' and
                            r['turnover_usd'] == '0.00' and r['minimum_usd'] == 'NOT_APPLICABLE' and
                            r['actual_depth'] == 'UNKNOWN' for r in buys))
        with self.assertRaises(source.Stop):
            self.calculate(rows[:-1])

    def test_unknown_does_not_assert_bounds(self):
        with patch.object(depth, 'MAX_HALF_STATES', 0), patch.object(depth, 'MAX_COMPLEMENT_NODES', 0):
            summaries, _, witnesses, _ = self.calculate(self.rows)
        self.assertTrue(all(row['status'] == 'UNKNOWN' and row['minimum_usd'] == 'UNKNOWN' and
                            row['guarantee_usd'] == 'UNKNOWN' and row['max_failure_usd'] == 'UNKNOWN' for row in summaries))
        self.assertEqual(witnesses, [])

    def test_vector_arithmetic_includes_buy_and_sell_commission(self):
        positions = [{'security_id': 'B', 'side': 'BUY', 'Q': 50, 'S': 20, 'L': 21},
                     {'security_id': 'S', 'side': 'SELL', 'Q': 50, 'S': 20, 'L': 19}]
        result = depth.analyze(positions, Fraction(9997, 10000))
        d1, passing = run.audit_witness(positions, {'B': 49, 'S': 49}, 'ambiguity_pass', result, Fraction(9997, 10000))
        d2, failing = run.audit_witness(positions, {'B': 48, 'S': 50}, 'ambiguity_fail', result, Fraction(9997, 10000))
        self.assertEqual((d1, d2, passing[0]['group_loss_usd_exact'], failing[0]['group_loss_usd_exact']),
                         (1960, 1960, '1/50', '10003/500000'))
        with self.assertRaises(ValueError):
            run.audit_witness(positions, {'B': 51, 'S': 49}, 'minimum', result, Fraction(9997, 10000))
        with self.assertRaises(ValueError):
            run.audit_witness(positions, {'B': 49}, 'minimum', result, Fraction(9997, 10000))

    def test_ambiguity_unknown_makes_overall_status_partial(self):
        stream = io.StringIO(newline='')
        writer = csv.DictWriter(stream, fieldnames=source.TRIAL_FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(self.rows)
        raw = stream.getvalue().encode()
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'out'
            with patch.object(source.Locked, 'read', return_value=raw), \
                 patch.object(source, 'load_context', return_value=(self.before, Fraction(9997, 10000))), \
                 patch.object(depth, '_find_ambiguity', return_value=('UNKNOWN', None, 0)):
                self.assertEqual(run.main(Path(temp), out), 0)
            status = json.loads((out / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'PARTIAL')
            self.assertGreater(status['ambiguity_unknown_groups'], 0)
            self.assertEqual({key: status[key] for key in run.CONTEXT}, run.CONTEXT)

    def test_missing_input_stop_keeps_all_context(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'out'
            self.assertEqual(run.main(Path(temp), out), 2)
            status = json.loads((out / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual({key: status[key] for key in run.CONTEXT}, run.CONTEXT)
            self.assertEqual({p.name for p in out.iterdir()}, {'status.json'})
            with self.assertRaises(FileExistsError):
                run.main(Path(temp), out)


if __name__ == '__main__':
    unittest.main()
