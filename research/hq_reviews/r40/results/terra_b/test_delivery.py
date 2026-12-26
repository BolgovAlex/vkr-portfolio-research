"""Проверки опубликованного интерфейса и границ чтения"""

import builtins
import csv
import hashlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
run = types.ModuleType('r40_terra_b_run_test')
run.__file__ = str(HERE / 'run.py')
sys.modules[run.__name__] = run
exec(compile((HERE / 'run.py').read_bytes(), run.__file__, 'exec'), run.__dict__)

INPUTS = {
    'research/hq_reviews/r39/results/terra_b/output/schedule.csv': '4e1e86dc674c1a8ccec74b2546f7759146345515727b89686eec6ed1ecfb400f',
    'research/hq_reviews/r39/results/terra_b/schedule.py': 'cf429061e7ef998cbd7a0523dcafe76c46a1c9c1101522360d946ea059dd0321',
    'research/hq_reviews/r40/inputs/fe.csv': '059ed5eeb984927ea0eeceacfd200d9e259443727f3c1fa8d25a41fec835de26',
    'research/hq_reviews/r37/inputs/between.csv': '4e1de28844a2e22b70d7ed797a6629ee29b5dba9f94658625aa81cecf1f19e90',
    'research/hq_reviews/r34/inputs/next.csv': 'aa0a4d9894d7a4e08de7c3f1efcc23fdf9c43482d6097e83c335789fbeed30db',
    'research/hq_reviews/r34/inputs/H.account.json': '8d6ed34e8b09268acf41f897fa61d5d52021b805aa0ef90b52ebb54199ba5dad',
    'research/hq_reviews/r34/inputs/H.queue.json': '8f3c836eb90d93e39a5a650358f34fb7432edbf04425ecc344fe8b8b8cbd056b',
    'research/hq_reviews/r34/inputs/B.account.json': '2dc4f29b4089a35e1268fbcb22158ad3d94dfd6d5fab42d30cf6cdde9c1ff20c',
    'research/hq_reviews/r34/inputs/B.queue.json': 'ac12524895d105cbb3679390d0743ece29fac94df4675c2e39229eb165339f70',
    'research/hq_reviews/r34/inputs/M.account.json': '38b0c0113011d02738126b88d04058cefa4a1d65776e5c22239fa79dc1039a75',
    'research/hq_reviews/r34/inputs/M.queue.json': '92e0aaa77940e2a012e32e9b0ce6e11b493c23a0d4ff87d11286d6a0477f982c',
}
EXPECTED_NOTICES = [
    {'model': model, 'security_id': 'CUSIP.337932107', 'origin': '2020-02-06',
     'planned_date': '2020-03-01', 'session': '2020-03-02', 'claim_usd': amount,
     'account_sha256': INPUTS[f'research/hq_reviews/r34/inputs/{model}.account.json'],
     'queue_sha256': INPUTS[f'research/hq_reviews/r34/inputs/{model}.queue.json'],
     'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN'}
    for model, amount in (('H', '68.25'), ('B', '0'), ('M', '64.35'))
]


class DeliveryTest(unittest.TestCase):
    def test_exact_notices_and_versions(self):
        result = run.load_notices().compute(ROOT)
        self.assertEqual(EXPECTED_NOTICES, result['notices'])
        self.assertEqual(INPUTS, {r['path']: r['sha256'] for r in result['input_versions']})

    def test_only_allowed_inputs_are_read_and_remain_unchanged(self):
        allowed = {ROOT / path for path in INPUTS}
        before = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in allowed}
        module = run.load_notices()
        seen = set()
        original_io_open = io.open
        original_open = builtins.open

        def observe(file):
            if isinstance(file, (str, Path)):
                path = Path(file).resolve()
                if path.is_relative_to(ROOT / 'research'):
                    self.assertIn(path, allowed, f'лишний вход: {path}')
                    seen.add(path)

        def checked_io(file, *args, **kwargs):
            observe(file)
            return original_io_open(file, *args, **kwargs)

        def checked_open(file, *args, **kwargs):
            observe(file)
            return original_open(file, *args, **kwargs)

        with patch('io.open', side_effect=checked_io), patch('builtins.open', side_effect=checked_open):
            module.compute(ROOT)
        self.assertEqual(allowed, seen)
        self.assertEqual(before, {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in allowed})
        self.assertEqual(INPUTS, {str(path.relative_to(ROOT)): digest for path, digest in before.items()})

    def test_missing_input_is_unknown_and_emits_no_partial_result(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'missing'
            output = Path(directory) / 'out'
            with self.assertRaises(Exception) as caught:
                run.build(root, output)
            self.assertEqual('UNKNOWN', getattr(caught.exception, 'status', None))
            self.assertFalse(output.exists())

    def test_emitted_csv_contract_and_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'out'
            run.build(ROOT, output)
            with (output / 'notices.csv').open(encoding='utf-8', newline='') as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(list(run.NOTICE_FIELDS), reader.fieldnames)
                rows = list(reader)
                self.assertEqual(EXPECTED_NOTICES, rows)
            module = run.load_notices()
            self.assertTrue(module.validate_notices(rows, module.load_snapshot(ROOT)))
            self.assertEqual({'notices.csv', 'input_versions.csv', 'output.sha256'},
                             {p.name for p in output.iterdir()})
            for line in (output / 'output.sha256').read_text(encoding='utf-8').splitlines():
                digest, name = line.split('  ')
                self.assertEqual(digest, hashlib.sha256((output / name).read_bytes()).hexdigest())


if __name__ == '__main__':
    unittest.main()
