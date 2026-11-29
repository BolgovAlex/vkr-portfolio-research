import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import prepare_universe
import verify_universe

HERE = Path(__file__).resolve().parent


class UniverseTests(unittest.TestCase):
    def setUp(self):
        self.source = prepare_universe.SOURCE
        self.receipt = json.loads((HERE/'universe-receipt.json').read_text())
        self.table = (HERE/'universe.csv').read_bytes()

    def test_input_hash_rejects_change(self):
        data = self.source.read_bytes()
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            prepare_universe.select_universe(data[:-1]+bytes([data[-1]^1]))

    def test_hash_rejects_table_change(self):
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            path=Path(tmp)/'universe.csv'
            path.write_bytes(self.table.replace(b',AAPL,',b',AAAA,'))
            with self.assertRaisesRegex(ValueError, 'universe hash mismatch'):
                verify_universe.verify(self.source,path,self.receipt)

    def test_independent_check_rejects_rehashed_wrong_ticker(self):
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            path=Path(tmp)/'universe.csv'
            changed=self.table.replace(b',AAPL,',b',AAAA,')
            self.assertNotEqual(changed,self.table)
            path.write_bytes(changed)
            receipt=dict(self.receipt, frozen_universe_sha256=hashlib.sha256(changed).hexdigest())
            with self.assertRaisesRegex(ValueError, 'differs from analytical audit'):
                verify_universe.verify(self.source,path,receipt)


if __name__=='__main__':
    unittest.main()
