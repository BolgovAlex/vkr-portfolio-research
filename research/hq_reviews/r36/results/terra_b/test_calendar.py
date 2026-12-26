"""Проверки классификации сроков по закрепленному календарю"""

import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import calendar_audit as calendar


class CalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = calendar.parse_csv((ROOT / calendar.EVENTS).read_bytes())
        cls.sessions = calendar.parse_csv((ROOT / calendar.SESSIONS).read_bytes())
        cls.days = tuple(r['date'] for r in cls.sessions)
        cls.result = calendar.compute(ROOT)

    def test_complete_source_partition_and_status_preservation(self):
        result = self.result
        self.assertEqual(len(result['rows']), 151)
        self.assertEqual(len(result['excluded']), 1)
        self.assertEqual({r['category']: r['count'] for r in result['summary']}, {
            'ON_SESSION': 121, 'BETWEEN_SESSIONS': 4, 'OUTSIDE_WINDOW': 13, 'UNKNOWN': 13,
            'PAYMENT_EVENT_TOTAL': 151, 'NON_DIVIDEND_EXCLUDED': 1, 'SOURCE_EVENT_TOTAL': 152,
        })
        source = {(r['signal'], r['date'], r['security_id'], r['event_type']): r for r in self.events}
        for row in result['rows']:
            key = row['signal'], row['origin'], row['security_id'], row['event_type']
            original = source[key]
            self.assertEqual((row['source_status'], row['source_usability']),
                             (original['source_status'], original['usability']))
            self.assertEqual((row['actual_payment'], row['cash_available']),
                             (original['actual_payment'], original['cash_available']))
            self.assertEqual(row['planned_date'], original['scheduled_date'] or 'UNKNOWN')
            self.assertEqual(row['cash_per_share_usd'], original['cash_per_share_usd'] or 'UNKNOWN')
        split = result['excluded'][0]
        self.assertEqual((split['event_type'], split['source_usability'], split['exclusion_reason']),
                         ('splits', 'STOP', 'SPLIT_CASH_UNRESOLVED'))
        self.assertEqual((split['cash_per_share_usd'], split['planned_date'], split['actual_payment'],
                          split['cash_available']), ('UNKNOWN', 'UNKNOWN', 'UNKNOWN', 'UNKNOWN'))

    def test_between_sessions_have_both_exact_neighbors(self):
        rows = [r for r in self.result['rows'] if r['calendar_class'] == 'BETWEEN_SESSIONS']
        self.assertEqual([(r['symbol'], r['planned_date'], r['previous_session'], r['next_session']) for r in rows], [
            ('FE', '2020-03-01', '2020-02-28', '2020-03-02'),
            ('D', '2020-06-20', '2020-06-19', '2020-06-22'),
            ('D', '2020-09-20', '2020-09-18', '2020-09-21'),
            ('D', '2020-12-20', '2020-12-18', '2020-12-21'),
        ])

    def test_first_last_unknown_and_invalid_dates(self):
        for day in ('2020-01-02', '2020-12-30'):
            self.assertEqual(calendar.classify(day, self.days), ('ON_SESSION', 'NOT_APPLICABLE', 'NOT_APPLICABLE'))
        for value in ('', None, 'UNKNOWN'):
            self.assertEqual(calendar.classify(value, self.days), ('UNKNOWN', 'UNKNOWN', 'UNKNOWN'))
        for value in ('2020-02-30', '2020-03-1', '03/01/2020', 0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'invalid_planned_date'):
                calendar.classify(value, self.days)

    def test_outside_window_never_searches_for_neighbors(self):
        with patch.object(calendar, 'bisect_left', side_effect=AssertionError('outside calendar lookup')):
            self.assertEqual(calendar.classify('2019-12-31', self.days),
                             ('OUTSIDE_WINDOW', 'NOT_LOOKED_UP', 'NOT_LOOKED_UP'))
            self.assertEqual(calendar.classify('2020-12-31', self.days),
                             ('OUTSIDE_WINDOW', 'NOT_LOOKED_UP', 'NOT_LOOKED_UP'))
        self.assertTrue(all((r['previous_session'], r['next_session']) == ('NOT_LOOKED_UP', 'NOT_LOOKED_UP')
                            for r in self.result['rows'] if r['calendar_class'] == 'OUTSIDE_WINDOW'))

    def test_repeated_event_or_session_is_rejected(self):
        duplicate_events = copy.deepcopy(self.events)
        duplicate_events.append(copy.deepcopy(duplicate_events[0]))
        with self.assertRaisesRegex(ValueError, 'duplicate_event_key'):
            calendar.audit(duplicate_events, self.sessions)
        duplicate_sessions = copy.deepcopy(self.sessions)
        duplicate_sessions.append(copy.deepcopy(duplicate_sessions[0]))
        with self.assertRaisesRegex(ValueError, 'invalid_session_calendar'):
            calendar.audit(self.events, duplicate_sessions)

    def test_missing_and_modified_inputs_are_stops(self):
        original_read = Path.read_bytes
        for path in calendar.INPUT_PINS:
            target = (ROOT / path).resolve()

            def absent(file):
                if file.resolve() == target:
                    raise FileNotFoundError('missing input')
                return original_read(file)

            def modified(file):
                raw = original_read(file)
                return raw + b' ' if file.resolve() == target else raw

            with self.subTest(path=path, case='missing'), patch.object(Path, 'read_bytes', absent):
                with self.assertRaisesRegex(ValueError, 'input_unavailable'):
                    calendar.compute(ROOT)
            with self.subTest(path=path, case='modified'), patch.object(Path, 'read_bytes', modified):
                with self.assertRaisesRegex(ValueError, 'input_hash_mismatch'):
                    calendar.compute(ROOT)

    def test_compute_reads_only_authorized_inputs(self):
        original_read = Path.read_bytes
        used = []

        def observed(file):
            used.append(file.resolve().relative_to(ROOT).as_posix())
            return original_read(file)

        with patch.object(Path, 'read_bytes', observed):
            repeated = calendar.compute(ROOT)
        self.assertEqual(set(used), set(calendar.INPUT_PINS))
        self.assertEqual(repeated, self.result)
        self.assertEqual(repeated['input_versions'], dict(sorted(calendar.INPUT_PINS.items())))


if __name__ == '__main__':
    unittest.main()
