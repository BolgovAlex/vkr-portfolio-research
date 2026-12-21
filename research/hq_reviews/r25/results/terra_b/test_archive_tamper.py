#!/usr/bin/env python3
"""Подмены архивных прав в памяти, без изменения входов и без сделок"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


ROOT = Path(__file__).resolve().parents[5]
FINAL_EVENTS = ROOT / 'research/hq_reviews/r25/results/terra_b/final/events.csv'
PILOT = ROOT / 'research/hq_reviews/r25/pilot/nominal'


class ArchiveTamperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = run.rows(FINAL_EVENTS)

    def test_baseline(self):
        issues = []
        links, prefix_ok = run.link_short(ROOT, self.events, issues)
        self.assertTrue(prefix_ok)
        self.assertEqual(len(links), 30)
        self.assertTrue(all(r['status'] == 'MATCH' for r in links))
        self.assertEqual(issues, [])

    def test_removed_source_event_is_blocked(self):
        modified = [r for r in self.events if not (r['signal'] == '2019-12-31' and
                    r['date'] == '2020-01-02' and r['security_id'] == 'CUSIP.871829107')]
        issues = []
        links, _ = run.link_short(ROOT, modified, issues)
        self.assertTrue(any(r['status'] == 'STOP' and r['security_id'] == 'CUSIP.871829107' for r in links))
        self.assertTrue(any(r['status'] == 'STOP' for r in issues))

    def test_changed_zero_payment_is_blocked(self):
        original = run.rows
        def altered(path):
            data = original(path)
            if path == PILOT / 'full/events.csv':
                target = [r for r in data if r['model'] == 'B' and r['date'] == '2020-01-24'
                          and r['type'] == 'dividend_payment' and r['security_id'] == 'CUSIP.871829107']
                self.assertEqual(len(target), 1)
                target[0]['amount_usd'] = '0.45'
            return data
        issues = []
        with patch.object(run, 'rows', side_effect=altered):
            links, _ = run.link_short(ROOT, self.events, issues)
        self.assertTrue(any(r['status'] == 'STOP' and r['kind'] == 'payment' for r in links))
        self.assertTrue(any(r['status'] == 'STOP' for r in issues))

    def test_changed_zero_planned_right_is_blocked(self):
        original = run.rows
        def altered(path):
            data = original(path)
            if path == PILOT / 'prefix/planned_open_rights.csv':
                target = [r for r in data if r['model'] == 'B' and r['origin'] == '2020-01-09'
                          and r['security_id'] == 'CUSIP.92343V104']
                self.assertEqual(len(target), 1)
                self.assertEqual(target[0]['amount_usd'], '0')
                target[0]['scheduled_date'] = '2020-02-04'
            return data
        issues = []
        with patch.object(run, 'rows', side_effect=altered):
            _, prefix_ok = run.link_short(ROOT, self.events, issues)
        self.assertFalse(prefix_ok)
        self.assertTrue(any(r['status'] == 'STOP' for r in issues))


if __name__ == '__main__':
    unittest.main(verbosity=2)
