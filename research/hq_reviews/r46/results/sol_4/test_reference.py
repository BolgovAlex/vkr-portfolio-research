"""Проверки независимого этапа сверки на искусственных строках"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reference import REFERENCE, compare_rows
from run import write_comparison, write_independent
from source import Stop


ROOT = Path(__file__).resolve().parents[5]


def level(index, signed='0', price='1999'):
    return {'case': 'WALK', 'model': 'H', 'security_id': 'X', 'level': str(index), 'price_cents': price,
            'signed_qty': signed, 'scope': 'SYNTHETIC_ONLY'}


class ReferenceTests(unittest.TestCase):
    def test_exact_key_match_with_permuted_rows(self):
        rows = [level(1, '12'), level(2)]
        result = compare_rows(rows, list(reversed(rows)))
        self.assertEqual((result['status'], result['matched_levels'], result['matched_zero_levels']), ('PASS', 2, 1))

    def test_zero_level_price_mismatch_stops_at_first_key(self):
        rows = [level(1, '12'), level(2), level(3)]
        result = compare_rows(rows, [level(3, '1'), level(2, price='2000'), level(1, '12')])
        self.assertEqual(result['status'], 'STOP')
        self.assertEqual(result['first_key'], {'case': 'WALK', 'model': 'H', 'security_id': 'X', 'level': 2})
        self.assertEqual(result['independent']['signed_qty'], '0')
        self.assertEqual(result['reference']['price_cents'], '2000')

    def test_reference_missing_zero_is_not_a_match(self):
        result = compare_rows([level(1, '12'), level(2)], [level(1, '12')])
        self.assertEqual(result['status'], 'STOP')
        self.assertEqual(result['first_key']['level'], 2)
        self.assertIsNone(result['reference'])

    def test_sign_and_scope_are_checked(self):
        row = level(1, '-7')
        for bad in [{**row, 'scope': 'UNKNOWN'}, {**row, 'signed_qty': '7'}]:
            with self.subTest(bad=bad):
                result = compare_rows([row], [bad])
                self.assertEqual(result['status'], 'STOP')
                self.assertEqual(result['matched_levels'], 0)

    def test_duplicate_key_carries_specific_identity(self):
        row = level(1)
        with self.assertRaises(Stop) as failure:
            compare_rows([row], [row, row])
        self.assertEqual(failure.exception.key['path'], REFERENCE)
        self.assertEqual(failure.exception.key['level'], 1)

    def test_mismatch_in_checkpoint_stops_before_reference_access(self):
        with tempfile.TemporaryDirectory() as work:
            out = Path(work)
            write_independent(ROOT, out)
            levels = out / 'levels.csv'
            levels.write_bytes(levels.read_bytes() + b'\n')
            with patch('reference.pinned_bytes') as read_reference:
                self.assertEqual(write_comparison(ROOT, out), 2)
                read_reference.assert_not_called()
            result = json.loads((out / 'comparison.json').read_text())
            self.assertEqual(result['first_key'], {'artifact': 'levels.csv'})
            self.assertEqual(result['status'], 'STOP')
            status = json.loads((out / 'status.json').read_text())
            self.assertEqual((status['transition'], status['real_execution']), ('STOP', 'UNKNOWN'))


if __name__ == '__main__':
    unittest.main()
