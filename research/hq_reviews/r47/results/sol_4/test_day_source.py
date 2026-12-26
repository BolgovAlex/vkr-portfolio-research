"""Авторские проверки дневных пакетов и выборочного чтения"""

import csv
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r47.results.sol_4.day_source import (INDEX_NAME, PACKETS_NAME, build_packets, event_lanes,
                                                               read_packet, write_packets)
from research.hq_reviews.r47.results.sol_4.inputs import (ARCHIVE, FIRST_SIGNAL, FRAME_FIELDS, FRAMES, PREP_SIGNAL,
                                                         SECOND_SIGNAL, Inputs, Stop, frame_index)


class DaySourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / PACKETS_NAME
        self.index = self.data.with_name(INDEX_NAME)

    def test_pinned_frames_separate_old_payments_from_new_ex(self):
        sources = Inputs(ROOT)
        packets = build_packets(sources, frame_index(sources.table(FRAMES, FRAME_FIELDS)))
        self.assertEqual(len(packets), 22)
        self.assertEqual(sum(len(packet['new_ex']) for packet in packets), 5)
        self.assertEqual([(packet['date'], len(packet['new_ex'])) for packet in packets if packet['planned_payments']],
                         [('2020-01-21', 0), ('2020-01-24', 0), ('2020-02-03', 0)])
        write_packets(self.data, self.index, packets)
        second = read_packet(self.data, SECOND_SIGNAL, '2020-02-03')
        self.assertEqual(second['universe_count'], 22)
        self.assertEqual(second['next_session_after_signal'], '2020-02-03')
        self.assertEqual(second['archive_version_timeliness'], 'UNKNOWN')
        due, = second['planned_payments']
        self.assertEqual((due['origin'], due['source_signal'], due['per_share_usd']),
                         ('2020-01-09', FIRST_SIGNAL, '0.615'))
        self.assertEqual((due['actual_credit'], due['actual_available']), ('UNKNOWN', 'UNKNOWN'))
        self.assertEqual(second['submission'], 'STOP')

    def test_disparate_dates_and_duplicate_ex(self):
        ex = {'date': '2020-01-06', 'security_id': 'X', 'per_share_usd': '0.32', 'scheduled_date': '2020-01-21'}
        frames = {(FIRST_SIGNAL, day): {'scope': ARCHIVE} for day in ('2020-01-06', '2020-01-21')}
        universes = {FIRST_SIGNAL: {'X': {}}}
        new, due = event_lanes({FIRST_SIGNAL: [ex]}, universes, frames)
        self.assertFalse(new[(FIRST_SIGNAL, '2020-01-21')])
        self.assertFalse(due['2020-01-06'])
        self.assertEqual(due['2020-01-21'][0]['origin'], new[(FIRST_SIGNAL, '2020-01-06')][0]['origin'])
        with self.assertRaisesRegex(Stop, 'duplicate dividend'):
            event_lanes({FIRST_SIGNAL: [ex, ex]}, universes, frames)

    def test_lookup_reads_exact_byte_range_in_supplied_payload(self):
        first = dict(signal=FIRST_SIGNAL, date='2020-01-02', scope=ARCHIVE)
        second = {**first, 'date': '2020-01-03'}
        write_packets(self.data, self.index, [first, second])
        with self.index.open(newline='') as handle:
            record = list(csv.DictReader(handle))[1]
        real_open = Path.open
        observed = []

        @contextmanager
        def instruments(path, *args, **kwargs):
            with real_open(path, *args, **kwargs) as handle:
                if path == self.data:
                    access = Mock(wraps=handle)
                    observed.append(access)
                    yield access
                else:
                    yield handle

        with patch.object(Path, 'open', instruments):
            self.assertEqual(read_packet(self.data, FIRST_SIGNAL, second['date']), second)
        self.assertEqual(len(observed), 1)
        observed[0].read.assert_called_once_with(int(record['size_bytes']))
        observed[0].seek.assert_called_with(int(record['offset_bytes']))

    def test_damaged_packet_and_missing_key_stop(self):
        day = '2020-01-02'
        write_packets(self.data, self.index, [dict(signal=FIRST_SIGNAL, date=day, scope=ARCHIVE)])
        payload = self.data.read_bytes()
        self.data.write_bytes(b' ' + payload[1:])
        with self.assertRaisesRegex(Stop, 'SHA mismatch') as failure:
            read_packet(self.data, FIRST_SIGNAL, day)
        self.assertEqual(failure.exception.key, {'signal': FIRST_SIGNAL, 'date': day})
        with self.assertRaisesRegex(Stop, 'missing or duplicated'):
            read_packet(self.data, FIRST_SIGNAL, '2020-01-03')

    def test_preparation_label_stops_before_file_access(self):
        with patch.object(Path, 'open', side_effect=AssertionError('unexpected file access')):
            with self.assertRaisesRegex(Stop, 'no R21 archive'):
                read_packet(self.data, PREP_SIGNAL, '2020-03-02')


if __name__ == '__main__':
    unittest.main()
