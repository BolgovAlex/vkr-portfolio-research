"""Проверки закрепленных входов, связки и отказов на подменах"""

import copy
import hashlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loader

ROOT = Path(__file__).resolve().parents[5]


class LoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        locked = loader.Locked(ROOT)
        cls.limits = loader.csv_rows(locked.read(loader.LIMITS), loader.LIMIT_FIELDS)
        cls.book_rows = loader.csv_rows(locked.read(loader.BOOKS), loader.BOOK_FIELDS)
        cls.depth_rows = loader.csv_rows(locked.read(loader.DEPTH), loader.DEPTH_FIELDS)
        cls.books, cls.refs, cls.r35, cls.r37, cls.hashes = loader.read_inputs(ROOT)

    def test_exact_input_coverage_and_r37_thresholds(self):
        self.assertEqual(set(self.hashes), set(loader.PINS))
        self.assertEqual(self.hashes, loader.PINS)
        self.assertEqual(len(self.limits), 11)
        self.assertEqual({m: len(b['positions']) for m, b in self.books.items()}, {'H': 4, 'B': 3, 'M': 4})
        self.assertEqual(len(self.refs), 18)
        seen = []
        original = loader.Locked.read

        def audited(locked, path):
            seen.append(path)
            return original(locked, path)

        with patch.object(loader.Locked, 'read', new=audited):
            loader.read_inputs(ROOT)
        self.assertCountEqual(seen, loader.PINS)
        self.assertEqual(len(seen), 5)

    def test_hash_missing_forbidden_and_no_symlink_read(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            (root / 'nested').mkdir()
            (root / 'nested' / 'allowed').write_bytes(b'correct')
            digest = hashlib.sha256(b'correct').hexdigest()
            with patch.dict(loader.PINS, {'nested/allowed': digest}, clear=True):
                locked = loader.Locked(root)
                self.assertEqual(locked.read('nested/allowed'), b'correct')
                with self.assertRaises(loader.Stop):
                    locked.read('not_allowed')
                (root / 'nested' / 'allowed').write_bytes(b'changed')
                with self.assertRaisesRegex(loader.Stop, 'SHA mismatch'):
                    locked.read('nested/allowed')
                (root / 'nested' / 'allowed').unlink()
                with self.assertRaisesRegex(loader.Stop, 'unavailable'):
                    locked.read('nested/allowed')
                (root / 'outside').write_bytes(b'correct')
                (root / 'nested' / 'allowed').symlink_to(root / 'outside')
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink target opened')):
                    with self.assertRaisesRegex(loader.Stop, 'symlink'):
                        locked.read('nested/allowed')
                (root / 'nested' / 'allowed').unlink()
                (root / 'nested').rmdir()
                (root / 'another').mkdir()
                (root / 'another' / 'allowed').write_bytes(b'correct')
                (root / 'nested').symlink_to(root / 'another', target_is_directory=True)
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink parent opened')):
                    with self.assertRaisesRegex(loader.Stop, 'symlink'):
                        locked.read('nested/allowed')

    def test_csv_and_join_reject_missing_duplicate_or_contradictions(self):
        with self.assertRaises(loader.Stop):
            loader.csv_rows(b'a,b\n1,2\n', loader.LIMIT_FIELDS)
        variants = []
        x = copy.deepcopy(self.limits)
        variants.append(x[:-1])
        variants.append(x + [copy.deepcopy(x[0])])
        x = copy.deepcopy(self.limits)
        x[0]['authorization'] = 'GRANTED'
        variants.append(x)
        x = copy.deepcopy(self.limits)
        x[0]['mark_usd'] = '0.001'
        variants.append(x)
        x = copy.deepcopy(self.limits)
        x[0]['signal'] = '2020-03-02'
        variants.append(x)
        for variant in variants:
            with self.subTest(variant=variant[0]), self.assertRaises(loader.Stop):
                loader.join_books(variant, self.book_rows)
        rows = copy.deepcopy(self.book_rows)
        rows[0]['nav_usd'] = '0'
        with self.assertRaises(loader.Stop):
            loader.join_books(self.limits, rows)
        rows = copy.deepcopy(self.book_rows)
        rows[0]['conditional_net_at_limits_usd'] = '0'
        with self.assertRaises(loader.Stop):
            loader.join_books(self.limits, rows)

    def test_r37_references_reject_changed_threshold_or_known_actual_depth(self):
        for field, value in (('minimum_usd', '999999999'), ('largest_failure_usd', '999999999'),
                             ('guarantee_usd', '999999999'), ('gap_usd', '999999999'), ('actual_depth', 'KNOWN')):
            rows = copy.deepcopy(self.depth_rows)
            rows[0][field] = value
            with self.subTest(field=field), self.assertRaises(loader.Stop):
                loader.check_references(self.books, rows, self.r35, self.r37)
        with self.assertRaises(loader.Stop):
            loader.check_references(self.books, self.depth_rows[:-1], self.r35, self.r37)


if __name__ == '__main__':
    unittest.main()
