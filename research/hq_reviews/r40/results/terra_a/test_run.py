"""Изолированные проверки передачи порогов и отказов R40"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
import solver
import source

ROOT = Path(__file__).resolve().parents[5]


class RunTests(unittest.TestCase):
    def test_only_three_unknown_all_groups_are_solved(self):
        calls = []

        def no_budget(positions):
            calls.append(positions)
            return solver.solve(positions, max_steps=0)

        rows, witnesses, proofs, hashes = run.calculate(ROOT, no_budget)
        self.assertEqual(len(rows), 9)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(proofs), 3)
        self.assertEqual(hashes, source.PINS)
        self.assertEqual(sum(r['origin'] == 'TRANSFER_R39' for r in rows), 6)
        self.assertEqual(sum(r['status'] == 'UNKNOWN' for r in rows), 3)
        for row in rows:
            self.assertEqual(row['actual_depth'], 'UNKNOWN')
            self.assertEqual(row['execution'], 'UNKNOWN')
            if row['side'] == 'ALL':
                self.assertEqual(row['prior_r39_status'], 'UNKNOWN')
                self.assertEqual(row['minimum_usd'], 'UNKNOWN')
                self.assertEqual(row['max_failure_usd'], 'UNKNOWN')
                self.assertEqual(row['guarantee_usd'], 'UNKNOWN')
                self.assertEqual(row['minimum_lower_usd'], row['necessary_bound_usd'])
            else:
                self.assertEqual(row['prior_r39_status'], 'OK')
                self.assertEqual(row['status'], 'OK')
        self.assertTrue(all(row['witness'] == 'known_pass' for row in witnesses))

    def test_witness_exact_fee_and_attainment(self):
        positions = [{'security_id': 'B', 'side': 'BUY', 'Q': 50, 'S': 20, 'L': 21},
                     {'security_id': 'S', 'side': 'SELL', 'Q': 50, 'S': 20, 'L': 19}]
        result = solver.solve(positions)
        self.assertEqual(result['status'], 'OK')
        d1, passing = run.audit_witness(positions, {'B': 49, 'S': 49}, 'ambiguity_pass', result)
        d2, failing = run.audit_witness(positions, {'B': 48, 'S': 50}, 'ambiguity_fail', result)
        self.assertEqual((d1, d2, passing[0]['group_loss_usd_exact'], failing[0]['group_loss_usd_exact']),
                         (1960, 1960, '1/50', '10003/500000'))
        with self.assertRaises(ValueError):
            run.audit_witness(positions, {'B': 51, 'S': 49}, 'minimum', result)
        with self.assertRaises(ValueError):
            run.audit_witness(positions, {'B': 49}, 'minimum', result)

    def test_submission_trading_and_transition_remain_stopped(self):
        for key in ('FE', 'submission', 'trading', 'transition_2020_03_02'):
            self.assertEqual(run.CONTEXT[key], 'STOP')
        self.assertEqual(run.CONTEXT['actual_depth'], 'UNKNOWN')
        self.assertEqual(run.CONTEXT['actual_execution'], 'UNKNOWN')
        self.assertEqual(run.CONTEXT['authorization'], '72_NOT_GRANTED')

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

    def test_empty_or_invalid_witness_rejected(self):
        positions = [{'security_id': 'X', 'side': 'SELL', 'Q': 2, 'S': 100, 'L': 95}]
        result = solver.solve(positions)
        with self.assertRaises(ValueError):
            run.audit_witness(positions, {}, 'minimum', result)
        with self.assertRaises(ValueError):
            run.audit_witness(positions, {'X': -1}, 'minimum', result)


if __name__ == '__main__':
    unittest.main()
