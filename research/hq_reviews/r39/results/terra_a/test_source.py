"""Проверки разрешенных входов и полного пакета R39"""

import copy
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import source

ROOT = Path(__file__).resolve().parents[5]
GENERATOR = 'research/hq_reviews/r39/trial.py'
GENERATOR_SHA = '1b1dae61351e588b05fc034beb105b5489772eef2200a659b780394a13963a75'


def checked_trial_generator(root):
    root = Path(root).resolve()
    path = root / GENERATOR
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError) as error:
        raise source.Stop('generator path resolution failed', {'path': GENERATOR}) from error
    source.require(resolved == path, 'generator path follows symlink', {'path': GENERATOR})
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise source.Stop('generator unavailable', {'path': GENERATOR}) from error
    source.require(hashlib.sha256(raw).hexdigest() == GENERATOR_SHA, 'generator SHA mismatch', {'path': GENERATOR})
    execute = "import sys; p=sys.argv[1]; __file__=p; sys.argv=[p]; exec(compile(sys.stdin.buffer.read(), p, 'exec'))"
    return subprocess.check_output([sys.executable, '-I', '-B', '-c', execute, str(path)], cwd=root, input=raw)


class SourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        locked = source.Locked(ROOT)
        cls.before, cls.net = source.load_context(locked)
        cls.trial = source.csv_rows(locked.read(source.TRIAL), source.TRIAL_FIELDS)
        cls.hashes = dict(locked.used)

    def test_before_filter_does_not_validate_other_cases(self):
        raw = b'case,mark\nBEFORE,123\nAFTER\n'
        self.assertEqual(source.csv_rows(raw, ('case', 'mark'), before_only=True), [{'case': 'BEFORE', 'mark': '123'}])
        with self.assertRaises(source.Stop):
            source.csv_rows(raw, ('case', 'mark'))

    def test_hashes_preparation_and_zero_rows(self):
        self.assertEqual(self.hashes, source.PINS)
        self.assertEqual(len(self.before), 59)
        rows = source.prepare_rows(self.before, self.trial)
        self.assertEqual(len(rows), 59)
        self.assertEqual(sum(r['side'] == 'ZERO' for r in rows), 19)
        self.assertEqual(sum(r['side'] == 'BUY' for r in rows), 29)
        self.assertEqual(sum(r['side'] == 'SELL' for r in rows), 11)
        self.assertEqual(rows, source.prepare_rows(self.before, list(reversed(self.trial))))
        generated = checked_trial_generator(ROOT)
        self.assertEqual(hashlib.sha256(generated).hexdigest(), source.PINS[source.TRIAL])

    def test_changed_or_linked_generator_refuses_before_execution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / GENERATOR
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed generator')
            with patch.object(subprocess, 'check_output', side_effect=AssertionError('unverified code executed')):
                with self.assertRaisesRegex(source.Stop, 'generator SHA mismatch'):
                    checked_trial_generator(root)
                path.unlink()
                canary = root / 'canary'
                canary.write_bytes(b'generator target')
                path.symlink_to(canary)
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink target opened')):
                    with self.assertRaisesRegex(source.Stop, 'generator path follows symlink'):
                        checked_trial_generator(root)
                path.unlink()
                path.parent.rmdir()
                other = root / 'other'
                other.mkdir()
                path.parent.symlink_to(other, target_is_directory=True)
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink parent opened')):
                    with self.assertRaisesRegex(source.Stop, 'generator path follows symlink'):
                        checked_trial_generator(root)

    def test_alternative_complete_package_does_not_depend_on_trial_values(self):
        changed = copy.deepcopy(self.trial)
        active_zero = next(key for key, row in self.before.items() if row['active'] and row['held'] == 0)
        for row in changed:
            if (row['model'], row['signal'], row['security_id']) == active_zero:
                row['cash_limited_signed'] = '+2'
                row['ignored_extra_field'] = 'allowed'
        prepared = source.prepare_rows(self.before, changed)
        target = next(row for row in prepared if (row['model'], row['signal'], row['security_id']) == active_zero)
        self.assertEqual((target['change'], target['after'], target['side']), (2, 2, 'BUY'))

    def test_duplicate_missing_foreign_fraction_short_and_inactive_are_stops(self):
        variants = [self.trial[:-1], self.trial + [copy.deepcopy(self.trial[0])]]
        for field, value in (('model', 'OTHER'), ('signal', '2020-03-02'),
                             ('security_id', 'UNKNOWN'), ('cash_limited_signed', '1.5'),
                             ('cash_limited_signed', '1e0'), ('cash_limited_signed', '')):
            rows = copy.deepcopy(self.trial)
            rows[0][field] = value
            variants.append(rows)
        rows = copy.deepcopy(self.trial)
        row = rows[0]
        key = (row['model'], row['signal'], row['security_id'])
        row['cash_limited_signed'] = str(-self.before[key]['held'] - 1)
        variants.append(rows)
        rows = copy.deepcopy(self.trial)
        row = next(r for r in rows if not self.before[(r['model'], r['signal'], r['security_id'])]['active'])
        row['cash_limited_signed'] = '0'
        variants.append(rows)
        for variant in variants:
            with self.subTest(first=variant[0]), self.assertRaises(source.Stop):
                source.prepare_rows(self.before, variant)

    def test_missing_hash_forbidden_and_symlinks_refuse_before_read(self):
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
                (other / 'allowed').write_bytes(b'correct')
                target.parent.symlink_to(other, target_is_directory=True)
                with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink parent opened')):
                    with self.assertRaisesRegex(source.Stop, 'symlink'):
                        locked.read('nested/allowed')


if __name__ == '__main__':
    unittest.main()
