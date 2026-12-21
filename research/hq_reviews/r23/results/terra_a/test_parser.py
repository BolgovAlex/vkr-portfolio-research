#!/usr/bin/env python3
"""Synthetic adversarial tests of the independent R23 raw parser; no market input."""
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

MODULE = Path(__file__).with_name('run.py')
spec = importlib.util.spec_from_file_location('r23_terra_a_run', MODULE)
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def book(ask=1_000_100, bid=999_900, ask_size=100, bid_size=100):
    fields = [ask, ask_size, bid, bid_size]
    for _ in range(9):
        fields.extend((r.EMPTY, 0, -r.EMPTY, 0))
    return (','.join(map(str, fields)) + '\n').encode()


def message(time, kind=1, price=1_000_100):
    return f'{time},{kind},1,100,{price},1\n'.encode()


def fixture_lines():
    # Synthetic data only. Repeated timestamps immediately before each boundary
    # make the last-in-file choice observable.
    times = [
        '35999.999999999999', '36000.000000000000', '36000.000000000000',
        '36000.099999999999', '36000.099999999999', '36000.100000000000',
        '43199.999999999999', '43199.999999999999', '43200.000000000000',
        '43200.000000000001', '55801.000000000000',
    ]
    messages = [message(t) for t in times]
    books = [book(ask=1_000_100 + 100*i, bid=999_900 - 100*i) for i in range(len(times))]
    return messages, books


def make_archive(folder, messages, books, name='SYN'):
    path = folder / (name + '.zip')
    stem = name + '_2012-06-21_34200000_57600000_'
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as z:
        z.writestr(stem + 'message_10.csv', b''.join(messages))
        z.writestr(stem + 'orderbook_10.csv', b''.join(books))
    meta = (path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest(), len(messages), '', '')
    return path, meta


def write_prefix(folder, messages, books):
    mp, bp = folder / 'msg', folder / 'book'
    mp.write_bytes(b''.join(messages))
    bp.write_bytes(b''.join(books))
    return mp, bp


class ParserTests(unittest.TestCase):
    def test_exact_picoseconds_and_bad_precision(self):
        self.assertEqual(r.parse_time(b'36000.000000000001'), 36000 * r.PS + 1)
        self.assertEqual(r.parse_time(b'35999.999999999999'), 36000 * r.PS - 1)
        self.assertNotEqual(r.parse_time(b'36000.000000000001'), r.parse_time(b'36000.000000000000'))
        with self.assertRaises(r.Stop):
            r.parse_time(b'36000.0000000000001')

    def test_raw_selection_and_prefix_causality(self):
        messages, books = fixture_lines()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            archive, meta = make_archive(folder, messages, books)
            with patch.dict(r.SOURCES, {'SYN': meta}):
                snapshots, detail, receipt = r.inspect_archive('SYN', archive, folder)
            self.assertEqual(snapshots[36000 * r.NS]['row'], 1)
            self.assertEqual(snapshots[36000 * r.NS]['age_ps'], 1)
            self.assertEqual(snapshots[36000 * r.NS + 100_000_000]['row'], 5)
            self.assertEqual(snapshots[36000 * r.NS + 100_000_000]['age_ps'], 1)
            self.assertEqual(snapshots[43200 * r.NS]['row'], 8)
            self.assertEqual(receipt['prefix_rows'], 8)
            self.assertEqual(receipt['prefix_snapshot_row'], 8)
            self.assertTrue(receipt['prefix_next_time_ge_bound'])
            # Inspect the actual physical prefix, not merely a logical filter
            self.assertEqual((folder / 'SYN.message').read_bytes(), b''.join(messages[:8]))
            self.assertEqual((folder / 'SYN.book').read_bytes(), b''.join(books[:8]))
            before = snapshots[43200 * r.NS], detail[43200 * r.NS]
            changed_future = books[:8] + [book(ask=2_000_000), book(ask=3_000_000)] + books[10:]
            archive, meta = make_archive(folder, messages, changed_future)
            with patch.dict(r.SOURCES, {'SYN': meta}):
                after_snapshots, after_detail, _ = r.inspect_archive('SYN', archive, folder)
            self.assertEqual(before, (after_snapshots[43200 * r.NS], after_detail[43200 * r.NS]))

    def test_prefix_rejects_exact_boundary_and_missing_pair(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            bound = 10 * r.NS
            messages = [message('9.9'), message('10.0')]
            mp, bp = write_prefix(folder, messages, [book(), book()])
            with self.assertRaisesRegex(r.Stop, 'prefix ordering/boundary'):
                r.scan_prefix(mp, bp, 'SYN', bound)
            mp, bp = write_prefix(folder, messages[:1], [])
            with self.assertRaisesRegex(r.Stop, 'prefix paired length'):
                r.scan_prefix(mp, bp, 'SYN', bound)
            mp, bp = write_prefix(folder, [message('9.9'), message('9.8')], [book(), book()])
            with self.assertRaisesRegex(r.Stop, 'prefix ordering/boundary'):
                r.scan_prefix(mp, bp, 'SYN', bound)

    def test_halt_quote_reopening_and_trading_resumption(self):
        messages = [message('1'), message('2', 7, -1), message('3', 7, 0), message('4', 7, 1)]
        books = [book()] * len(messages)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for count, bound_sec, status, reason in ((2, 2.5, 'UNKNOWN', 'HALTED'),
                                                      (3, 3.5, 'UNKNOWN', 'HALTED'),
                                                      (4, 4.5, 'OK', '')):
                mp, bp = write_prefix(folder, messages[:count], books[:count])
                snapshot, _ = r.scan_prefix(mp, bp, 'SYN', int(bound_sec * r.NS))
                self.assertEqual((snapshot['status'], snapshot['reason']), (status, reason))

    def test_stale_empty_locked_crossed_and_sentinel_hole(self):
        bound = 100 * r.NS
        asks, bids = r.parse_book(book())
        def previous(timestamp, aa=asks, bb=bids):
            return (1, timestamp, False, aa, bb, 'synthetic')
        self.assertEqual(r.build_snapshot('SYN', bound, previous(40*r.PS))[0]['status'], 'OK')
        self.assertEqual(r.build_snapshot('SYN', bound, previous(40*r.PS-1))[0]['reason'], 'STALE')
        self.assertEqual(r.build_snapshot('SYN', bound, previous(99*r.PS, [], bids))[0]['reason'], 'EMPTY_SIDE')
        for best_bid in (1_000_100, 1_000_200):
            self.assertEqual(r.build_snapshot('SYN', bound, previous(99*r.PS, asks, [[best_bid,1]]))[0]['reason'],
                             'LOCKED_OR_CROSSED')
        fields = book().decode().strip().split(',')
        fields[4:6] = ['1000200', '50']  # first level populated, second populated: valid
        fields[8:10] = [str(r.EMPTY), '0']
        fields[12:14] = ['1000300', '50']  # occupied level after an empty tail
        with self.assertRaisesRegex(r.Stop, 'book units/empty tail'):
            r.parse_book((','.join(fields)+'\n').encode())

    def test_missing_paired_archive_row_is_stop(self):
        messages, books = fixture_lines()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            archive, meta = make_archive(folder, messages, books[:-1])
            with patch.dict(r.SOURCES, {'SYN': meta}):
                with self.assertRaisesRegex(r.Stop, 'paired length'):
                    r.inspect_archive('SYN', archive, folder)

    def test_changed_side_and_row_offset_cannot_match_reference(self):
        messages, books = fixture_lines()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            archive, meta = make_archive(folder, messages, books)
            with patch.dict(r.SOURCES, {'SYN': meta}):
                reference, _, _ = r.inspect_archive('SYN', archive, folder)
            prepared = folder / 'input'
            prepared.mkdir()
            orders = prepared / 'orders.csv'
            orders.write_bytes(b'placeholder\n')
            for mutation in ('side', 'row'):
                saved = json.loads(json.dumps(list(reference.values())))
                selected = next(s for s in saved if s['bound_ns'] == 43200*r.NS)
                if mutation == 'side':
                    selected['asks'], selected['bids'] = selected['bids'], selected['asks']
                else:
                    selected['row'] += 1
                snap = prepared / 'snapshots.jsonl'
                snap.write_text(''.join(json.dumps(s, separators=(',', ':'), sort_keys=True)+'\n' for s in saved), encoding='utf-8')
                # Pin the mutant's file hash deliberately: mismatch must be caught
                # by independent content comparison, not only by the file SHA
                mutated_meta = meta[:3] + (r.sha_file(snap), r.sha_file(orders))
                with patch.dict(r.SOURCES, {'SYN': mutated_meta}):
                    with self.assertRaisesRegex(r.Stop, 'snapshot mismatch'):
                        r.load_prepared('SYN', prepared, reference)

    def test_shifted_valid_book_row_is_detected_by_independent_snapshot(self):
        messages, books = fixture_lines()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            archive, meta = make_archive(folder, messages, books)
            with patch.dict(r.SOURCES, {'SYN': meta}):
                reference, _, _ = r.inspect_archive('SYN', archive, folder)
            prepared = folder / 'input'
            prepared.mkdir()
            snap = prepared / 'snapshots.jsonl'
            snap.write_text(''.join(json.dumps(s, separators=(',', ':'), sort_keys=True)+'\n'
                                    for s in reference.values()), encoding='utf-8')
            orders = prepared / 'orders.csv'
            orders.write_bytes(b'placeholder\n')
            shifted = books.copy()
            shifted[7] = books[6]  # valid earlier book row substituted at the next message
            r.parse_book(shifted[7])
            archive, shifted_meta = make_archive(folder, messages, shifted)
            shifted_meta = shifted_meta[:3] + (r.sha_file(snap), r.sha_file(orders))
            with patch.dict(r.SOURCES, {'SYN': shifted_meta}):
                altered, _, _ = r.inspect_archive('SYN', archive, folder)
                with self.assertRaisesRegex(r.Stop, 'snapshot mismatch'):
                    r.load_prepared('SYN', prepared, altered)

    def test_missing_all_archives_retains_grid_and_returns_stop(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            out = folder / 'out'
            proc = subprocess.run([sys.executable, '-I', '-S', '-B', str(MODULE),
                                   str(folder / 'no_input'), str(out), str(folder / 'no_cache')],
                                  text=True, capture_output=True, check=False)
            self.assertEqual(proc.returncode, 1)
            self.assertIn('STOP incomplete release', proc.stderr)
            with (out / 'coverage.csv').open(newline='', encoding='utf-8') as f:
                cases = list(csv.DictReader(f))
            self.assertEqual(len(cases), 2592)
            self.assertEqual(len({case['case_id'] for case in cases}), 2592)
            self.assertEqual({case['status'] for case in cases}, {'UNKNOWN'})
            with (out / 'summary.csv').open(newline='', encoding='utf-8') as f:
                summary = list(csv.DictReader(f))
            self.assertEqual({s['delay_ms'] for s in summary}, {'0', '100', '1000'})
            for row in summary:
                self.assertEqual((row['cases'], row['available'], row['unavailable']), ('864', '0', '864'))
                self.assertEqual((row['known_signal_notional_cases'], row['unknown_signal_notional_cases']),
                                 ('0', '864'))
                self.assertEqual(row['coverage_notional_conditional'], 'UNKNOWN')
            stops = json.loads((out / 'stops.json').read_text(encoding='utf-8'))
            self.assertEqual({item['symbol'] for item in stops}, {'AMZN', 'INTC', 'MSFT'})


if __name__ == '__main__':
    unittest.main(verbosity=2)
