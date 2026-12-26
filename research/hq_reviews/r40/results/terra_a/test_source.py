"""Проверки разрешенных входов и передачи известных порогов R40"""

import copy
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source

ROOT = Path(__file__).resolve().parents[5]


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.package, cls.groups, cls.hashes = source.read_inputs(ROOT)

    def test_only_three_data_and_two_code_paths(self):
        self.assertEqual(self.hashes, source.PINS)
        seen = []
        original = source.Locked.read

        def audited(locked, path):
            seen.append(path)
            return original(locked, path)

        with patch.object(source.Locked, 'read', new=audited):
            package, groups, hashes = source.read_inputs(ROOT)
        self.assertCountEqual(seen, source.PINS)
        self.assertEqual(len(seen), 5)
        self.assertEqual((len(package), len(groups), hashes), (59, 9, source.PINS))
        self.assertEqual(sum(r['side'] != 'ZERO' for r in package), 41)
        self.assertEqual(sum(g['source']['status'] == 'OK' for g in groups.values()), 6)
        self.assertEqual(sum(g['source']['status'] == 'UNKNOWN' for g in groups.values()), 3)

    def test_discrete_guarantee_can_exceed_sufficient_bound(self):
        group = self.groups[('M', 'SELL')]
        row = group['source']
        guarantee = source.exact_cents(row['guarantee_usd'], {})
        failure = source.exact_cents(row['max_failure_usd'], {})
        self.assertLess(failure, group['bounds']['sufficient_cents'])
        self.assertGreater(guarantee, group['bounds']['sufficient_cents'])
        self.assertGreater(guarantee, failure)

    def test_before_filter_and_malformed_rows(self):
        raw = b'case,mark\nBEFORE,123\nAFTER\n'
        self.assertEqual(source.csv_rows(raw, ('case', 'mark'), before_only=True), [{'case': 'BEFORE', 'mark': '123'}])
        with self.assertRaises(source.Stop):
            source.csv_rows(raw, ('case', 'mark'))
        with self.assertRaises(source.Stop):
            source.csv_rows(b'other,mark\nBEFORE,123\n', ('case', 'mark'), before_only=True)

    def test_reject_bad_package_or_changed_depth_without_recalculation(self):
        original = source.csv_rows
        for case in ('missing_decision', 'duplicate_decision', 'fractional', 'mismatched_bound', 'known_all', 'observed_depth'):
            def altered(raw, fields, **kwargs):
                rows = copy.deepcopy(original(raw, fields, **kwargs))
                if fields == source.DECISION_FIELDS:
                    if case == 'missing_decision':
                        rows.pop()
                    elif case == 'duplicate_decision':
                        rows.append(copy.deepcopy(rows[0]))
                    elif case == 'fractional':
                        rows[0]['cash_limited_signed'] = '1.2'
                elif fields == source.DEPTH_FIELDS:
                    if case == 'mismatched_bound':
                        rows[0]['necessary_bound_usd'] = '0'
                    elif case == 'known_all':
                        next(r for r in rows if r['side'] == 'ALL')['status'] = 'OK'
                    elif case == 'observed_depth':
                        rows[0]['actual_depth'] = 'KNOWN'
                return rows
            with self.subTest(case=case), patch.object(source, 'csv_rows', new=altered), self.assertRaises(source.Stop):
                source.read_inputs(ROOT)

    def test_hash_missing_forbidden_and_symlinks_refuse_before_read(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / 'nested').mkdir()
            target = root / 'nested' / 'allowed'
            target.write_bytes(b'correct')
            digest = hashlib.sha256(b'correct').hexdigest()
            with patch.dict(source.PINS, {'nested/allowed': digest}, clear=True):
                locked = source.Locked(root)
                self.assertEqual(locked.read('nested/allowed'), b'correct')
                with self.assertRaises(source.Stop):
                    locked.read('forbidden')
                target.write_bytes(b'changed')
                with self.assertRaisesRegex(source.Stop, 'SHA mismatch'):
                    locked.read('nested/allowed')
                target.unlink()
                with self.assertRaisesRegex(source.Stop, 'unavailable'):
                    locked.read('nested/allowed')
                canary = root / 'canary'
                canary.write_bytes(b'correct')
                target.symlink_to(canary)
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink target opened')):
                    with self.assertRaisesRegex(source.Stop, 'symlink'):
                        locked.read('nested/allowed')
                target.unlink()
                target.parent.rmdir()
                other = root / 'other'
                other.mkdir()
                target.parent.symlink_to(other, target_is_directory=True)
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink parent opened')):
                    with self.assertRaisesRegex(source.Stop, 'symlink'):
                        locked.read('nested/allowed')


if __name__ == '__main__':
    unittest.main()
