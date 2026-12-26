"""Авторские проверки передачи рынка через публичную точку входа"""

import copy
import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r49.results.sol_4.inputs import EXAMPLES, KIT, SEED, TAPE, Sources, prepare
from research.hq_reviews.r49.results.sol_4.refusals import analyze_refusals
from research.hq_reviews.r49.results.sol_4.run import apply_market, execution_tables, late_changes, strict_stop


class IntegrationTests(unittest.TestCase):
    def test_strict_has_no_source_access(self):
        with patch.object(Sources, 'pinned', side_effect=AssertionError('unexpected source access')):
            result = strict_stop()
        self.assertEqual((result['status'], result['reason'], result['reads']), ('STOP', 'FE_NONSESSION', 0))

    def test_all_cases_and_admitted_sources(self):
        read_bytes = Path.read_bytes
        accesses = []
        allowed = {KIT, SEED, TAPE, EXAMPLES}

        def trace(path):
            relative = str(path.relative_to(ROOT))
            self.assertIn(relative, allowed)
            accesses.append(relative)
            return read_bytes(path)

        with patch.object(Path, 'read_bytes', trace):
            sources = Sources(ROOT)
            seed, tape, examples = prepare(sources)
            packets = apply_market(seed, tape, examples)
        self.assertEqual(set(accesses), allowed)
        self.assertEqual(len(accesses), len(allowed))
        tables = execution_tables(seed, packets)
        self.assertEqual(len(tables['packet_manifest.csv'][1]), 25)
        self.assertEqual(len(tables['fills.csv'][1]), 205)
        self.assertEqual(len(tables['deal_totals.csv'][1]), 75)
        self.assertTrue(all(row['t'] == 0 for row in tables['fills.csv'][1]))
        self.assertTrue(all(row['price_count'] == 19 and row['event_coverage_count'] == 24
                            for row in tables['packet_manifest.csv'][1]))
        rows = analyze_refusals(seed, packets)['refusals.csv'][1]
        refused = {(f['case'], f['model'], f['security_id']) for f in tables['fills.csv'][1]
                   if f['filled_signed_qty'] == 0}
        self.assertEqual(refused, {(f['case'], f['model'], f['security_id']) for f in rows})
        self.assertEqual(len(late_changes(rows)), 30)

    def test_reconciliation_compares_to_example_without_substitution(self):
        seed, tape, examples = prepare(Sources(ROOT))
        modified = copy.deepcopy(examples)
        modified['BUY_ONLY']['H']['fees'] += 1
        with self.assertRaisesRegex(ValueError, 'BUY_ONLY/H/D0'):
            apply_market(seed, tape, modified)

    def test_hq_can_load_public_function_by_file(self):
        script = Path(__file__).with_name('run.py')
        spec = importlib.util.spec_from_file_location('r49_market_hq_test', script)
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        role = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(role)
        self.assertTrue(callable(role.market))


if __name__ == '__main__':
    unittest.main()
