"""Проверки перечня цен и закрытой границы на изолированных входах"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import requirements
import run
import source

ROOT = Path(__file__).resolve().parents[5]


def synthetic_books():
    return {m: {'model': m, 'signal': source.SIGNAL, 'account_sha256': 'a' * 64,
                'queue_sha256': 'b' * 64, 'targets_sha256': 'c' * 64} for m in source.MODELS}


def ticket(book, sid, held=0, change=0, mark='10.00'):
    return {**synthetic_books()[book], 'security_id': sid, 'active': 'True', 'held': str(held),
            'target': str(held + change), 'change': str(change), 'mark_usd': mark, 'submission': 'STOP'}


def closed_request():
    return {'models': list(source.MODELS), 'market': 'US', 'scope': 'PREPARATION_ONLY', 'policy': 'STRICT',
            'signal': source.SIGNAL, 'boundary': source.BOUNDARY, 'transition': 'STOP', 'submission': 'STOP',
            'authorization': 'NOT_GRANTED', 'event_coverage': 'UNKNOWN', 'assembly': 'd' * 40,
            'allowed_new_observations': 0, 'allowed_optimizations': 0, 'allowed_trades': 0,
            'annual_slots_granted': 0, 'price_reads': 0}


class SyntheticTests(unittest.TestCase):
    def test_orders_and_held_purpose_survive_deduplication(self):
        rows = [ticket('H', 'BOTH', held=7), ticket('B', 'BOTH', change=5),
                ticket('M', 'VAL', held=2), ticket('H', 'BUY', change=9), ticket('B', 'ZERO', mark='')]
        positions = requirements.ticket_positions(rows, synthetic_books())
        requests = requirements.request_rows(requirements.dependencies(positions))
        self.assertEqual([(r['security_id'], r['order_books'], r['held_books'], r['required_books']) for r in requests],
                         [('BOTH', 'B', 'H', 'B|H'), ('BUY', 'H', 'NONE', 'H'), ('VAL', 'NONE', 'M', 'M')])
        self.assertTrue(all(r['source_status'] == 'NOT_REQUESTED' and r['price_reads'] == '0' for r in requests))

    def test_duplicate_and_mismatched_prices_across_books(self):
        row = ticket('H', 'SYNTHETIC', held=5)
        with self.assertRaisesRegex(source.Stop, 'duplicate ticket key'):
            requirements.ticket_positions([row, row.copy()], synthetic_books())
        with self.assertRaisesRegex(source.Stop, 'conflicting signal prices across books'):
            requirements.ticket_positions([row, ticket('B', 'SYNTHETIC', change=4, mark='10.01')], synthetic_books())

    def test_missing_held_mark_cannot_borrow_the_other_book_price(self):
        with self.assertRaisesRegex(source.Stop, 'missing or invalid signal price') as stopped:
            requirements.ticket_positions([ticket('B', 'SYNTHETIC', change=2), ticket('H', 'SYNTHETIC', held=8, mark='')],
                                           synthetic_books())
        self.assertEqual(stopped.exception.key, {'model': 'H', 'signal': source.SIGNAL, 'security_id': 'SYNTHETIC'})

    def test_guard_closes_the_boundary_before_other_input_reads(self):
        request = closed_request()
        source.validate_boundary(request)
        later = {**ticket('H', 'SYNTHETIC', held=4), 'signal': source.BOUNDARY}
        with self.assertRaisesRegex(source.Stop, 'outside the closed price boundary'):
            requirements.ticket_positions([later], synthetic_books())
        for change in ({'allowed_new_observations': 1}, {'price_reads': 1}, {'authorization': 'GRANTED'},
                       {'transition': 'READY'}, {'boundary': '2020-03-03'}, {'signal': source.BOUNDARY}):
            reads = []

            def only_request(locked, path):
                reads.append(path)
                self.assertEqual(path, source.REQUEST)
                return json.dumps({**request, **change}).encode()

            with self.subTest(change=change), patch.object(source.Locked, 'read', new=only_request):
                with self.assertRaises(source.Stop):
                    source.read_inputs(Path('/synthetic'))
                self.assertEqual(reads, [source.REQUEST])


class FixedInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request, cls.kit, cls.inputs, cls.hashes = source.read_inputs(ROOT)

    def test_hq_kit_pins_and_read_boundary(self):
        original = Path.read_bytes
        seen = []

        def audited(path):
            seen.append(str(path.relative_to(ROOT)))
            return original(path)

        with patch.object(Path, 'read_bytes', new=audited):
            request, kit, inputs, hashes = source.read_inputs(ROOT)
        self.assertCountEqual(seen, source.PINS)
        self.assertEqual(hashes, source.PINS)
        self.assertEqual(len(kit), 11)
        self.assertEqual(kit, request['inputs'])
        with patch.object(Path, 'open', side_effect=AssertionError('calculation attempted a file read')):
            requirements.evaluate(**inputs, kit=kit)

    def test_complete_plan_matches_holding_and_order_dependencies(self):
        original = copy.deepcopy(self.inputs)
        rows, counts = requirements.evaluate(**self.inputs, kit=self.kit)
        reverse = {k: list(reversed(v)) for k, v in self.inputs.items()}
        self.assertEqual((rows, counts), requirements.evaluate(**reverse, kit=self.kit))
        self.assertEqual(self.inputs, original)
        self.assertEqual((len(rows), len(self.inputs['tickets']), len(self.inputs['limits'])), (19, 59, 41))
        self.assertEqual({m: count['required_issues'] for m, count in counts.items()}, {'H': 18, 'B': 14, 'M': 18})
        self.assertEqual({m: count['held_without_order'] for m, count in counts.items()}, {'H': 5, 'B': 0, 'M': 4})
        for r in rows:
            selected = [t for t in self.inputs['tickets'] if t['security_id'] == r['security_id']]
            held = {t['model'] for t in selected if int(t['held']) > 0}
            orders = {t['model'] for t in selected if int(t['change']) != 0}
            self.assertEqual(r['held_books'], '|'.join(sorted(held)) or 'NONE')
            self.assertEqual(r['order_books'], '|'.join(sorted(orders)) or 'NONE')
            self.assertEqual(r['required_books'], '|'.join(sorted(held | orders)))
            self.assertEqual(tuple(r), run.REQUEST_FIELDS)

    def test_locked_limit_last_row_and_dependency_tampering(self):
        rows = self.inputs['limits']
        variants = [([*rows, rows[-1]], 'duplicate R43 limit key'),
                    ([*rows[:-1], {**rows[-1], 'limit_usd': '1.00'}], 'quantity or limit differs'),
                    (rows[:-1], 'incomplete R43 limit coverage')]
        for limits, description in variants:
            with self.subTest(description=description), self.assertRaisesRegex(source.Stop, description):
                requirements.evaluate(**{**self.inputs, 'limits': limits}, kit=self.kit)
        rows = self.inputs['conditions']
        conditions = [*rows[:-1], {**rows[-1], 'valuation_or_order_books': 'NONE'}]
        with self.assertRaisesRegex(source.Stop, 'R44 price dependencies differ'):
            requirements.evaluate(**{**self.inputs, 'conditions': conditions}, kit=self.kit)

    def test_missing_input_stop_keeps_closed_context(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            output = root / 'out'
            self.assertEqual(run.main(root, output), 2)
            self.assertEqual({p.name for p in output.iterdir()}, {'status.json'})
            status = json.loads((output / 'status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['status'], 'STOP')
            self.assertEqual(status['key'], {'path': source.REQUEST})
            self.assertEqual({k: status[k] for k in run.CONTEXT}, run.CONTEXT)

    def test_changed_request_and_links_refuse_before_use(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            path = root / source.REQUEST
            path.parent.mkdir(parents=True)
            path.write_bytes(b'changed')
            with self.assertRaisesRegex(source.Stop, 'SHA mismatch'):
                source.Locked(root).read(source.REQUEST)
            path.unlink()
            target = root / 'outside'
            target.write_bytes(b'test link')
            path.symlink_to(target)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('symlink opened')):
                with self.assertRaisesRegex(source.Stop, 'symlink'):
                    source.Locked(root).read(source.REQUEST)
                with self.assertRaisesRegex(source.Stop, 'not an allowed input'):
                    source.Locked(root).read('outside')


if __name__ == '__main__':
    unittest.main()
