"""Авторские проверки без обращения к таблице сверки"""

import csv
import json
import sys
import tempfile
import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import INDEPENDENT_TABLES, calculate, sha, write_independent
from source import PINS, Stop, read_inputs


ROOT = Path(__file__).resolve().parents[5]


class PipelineTests(unittest.TestCase):
    def test_independent_phase_reads_only_its_pins(self):
        read_bytes = Path.read_bytes
        with tempfile.TemporaryDirectory() as work:
            out = Path(work)
            accesses = []

            def observe(path):
                if path.is_relative_to(ROOT):
                    rel = str(path.relative_to(ROOT))
                    self.assertIn(rel, PINS)
                    accesses.append(rel)
                else:
                    self.assertTrue(path.is_relative_to(out))
                return read_bytes(path)

            with patch.object(Path, 'read_bytes', observe):
                manifest = write_independent(ROOT, out)
            self.assertEqual(Counter(accesses), Counter(PINS.keys()))
            self.assertFalse(manifest['reference_read'])
            self.assertEqual(manifest['orders'], 287)
            self.assertEqual(manifest['levels'], 1148)
            self.assertEqual(manifest['unknown_orders'], 0)
            self.assertEqual(manifest['output_sha256'], {name: sha(out / name) for name in INDEPENDENT_TABLES})
            self.assertEqual(json.loads((out / 'status.json').read_text())['reference_check'], 'NOT_READ')
            with (out / 'input_hashes.csv').open(newline='') as handle:
                self.assertEqual({row['path']: row['sha256'] for row in csv.DictReader(handle)}, PINS)

    def test_all_orders_and_partial_lag_thin_controls(self):
        orders, snapshots, _ = read_inputs(ROOT)
        (fills, levels, order_rows, groups, contrasts), securities = calculate(orders, snapshots)
        self.assertEqual(securities, 19)
        self.assertEqual(len(fills), 287)
        self.assertEqual(Counter((s['case'], s['model'], s['security_id']) for s in levels).most_common(1)[0][1], 4)
        self.assertEqual(sum(r['orders'] for r in groups), len(fills))
        self.assertEqual(sum(r['requested_shares'] for r in groups), sum(r['requested_qty'] for r in order_rows))
        for row in contrasts:
            self.assertEqual(Fraction(row['all_in_delta_usd']), Fraction(row['matched_qty_all_in_delta_usd'])
                             + Fraction(row['volume_effect_all_in_usd']))
            if row['case'] == 'LAG':
                self.assertEqual(row['delta_filled_qty'], 0)
                self.assertEqual(Fraction(row['spread_delta_usd']), 0)
                self.assertEqual(Fraction(row['depth_delta_usd']), 0)
                self.assertEqual(Fraction(row['move_delta_usd']), Fraction(row['matched_qty'], 25))
            else:
                self.assertLess(row['delta_filled_qty'], 0)
                self.assertGreater(Fraction(row['matched_qty_depth_delta_usd']), 0)

    def test_control_rejects_misattributed_volume_and_price(self):
        orders, snapshots, _ = read_inputs(ROOT)
        security = orders[0].security_id
        for case, field in [('LAG', 'ask_qty'), ('THIN', 'bid_cents')]:
            key = (case, security)
            levels = snapshots[key]
            changed = {**snapshots, key: ({**levels[0], field: levels[0][field] + 1}, *levels[1:])}
            with self.subTest(case=case), self.assertRaises(Stop) as failure:
                calculate(orders, changed)
            self.assertEqual(failure.exception.key, {'security_id': security, 'level': 1})


if __name__ == '__main__':
    unittest.main()
