"""Проверки изолированной описи мартовских условий"""

import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import calendar_check as calendar
import terms


class CalendarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = calendar.generate(ROOT)

    def test_calendar_covers_documents_and_keeps_source_stop(self):
        rows = self.result['rows']
        self.assertEqual(len(rows), 24)
        self.assertEqual(len({r['date'] for r in rows}), 22)
        self.assertEqual(sum(r['row_type'] == 'EMPTY_DAY' for r in rows), 14)
        self.assertEqual(sum(r['row_type'] == 'EVENT' for r in rows), 10)
        events = {r['symbol']: r for r in rows if r['row_type'] == 'EVENT'}
        expected = {
            'KMB': ('2020-03-05', '1.07'), 'PEP': ('2020-03-05', '0.955'),
            'WM': ('2020-03-05', '0.545'), 'EVRG': ('2020-03-06', '0.505'),
            'PEG': ('2020-03-09', '0.49'), 'AEE': ('2020-03-10', '0.495'),
            'VRSK': ('2020-03-12', '0.27'), 'DTE': ('2020-03-13', 'UNKNOWN'),
            'WMT': ('2020-03-19', '0.54'), 'RSG': ('2020-03-31', '0.405'),
        }
        self.assertEqual({symbol: (r['date'], r['per_share_usd']) for symbol, r in events.items()}, expected)
        self.assertEqual((events['DTE']['source_usability'], events['DTE']['provider_status'],
                          events['DTE']['planned_date']), ('STOP', 'STOP', 'UNKNOWN'))
        self.assertTrue(all(r['provider_status'] == 'CONDITIONAL' for symbol, r in events.items() if symbol != 'DTE'))
        self.assertTrue(all(r['future_quantity'] == r['future_amount_usd'] == 'UNKNOWN' for r in events.values()))
        self.assertTrue(all(r['new_right_created'] == 'NO' and r['actual_credit'] == r['cash_available'] == 'UNKNOWN'
                            for r in rows))
        self.assertEqual(rows[0]['account_reachability'], 'STOP_FE_2020_03_02')
        self.assertTrue(all(r['account_reachability'] == 'NOT_REACHED_STOP_FE_2020_03_02' for r in rows[1:]))

    def test_only_current_day_is_passed_to_each_slot(self):
        calls = []

        class Spy:
            INPUT_PINS = terms.INPUT_PINS

            @staticmethod
            def provide(slot, date, source_day, source_sha256):
                document = json.loads(source_day)
                self.assertEqual((document['signal'], document['date']), (slot['signal'], date))
                calls.append((date, slot['slot'], slot['model']))
                return terms.provide(slot, date, source_day, source_sha256)

        result = calendar.generate(ROOT, provider=Spy)
        self.assertEqual(result['rows'], self.result['rows'])
        self.assertEqual(len(calls), 66)
        for date in {r['date'] for r in result['rows']}:
            self.assertEqual([(n, m) for d, n, m in calls if d == date], [('7', 'H'), ('8', 'B'), ('9', 'M')])

    def test_missing_and_corrupt_documents_stop_before_current_day(self):
        from research.hq_reviews.r34 import march
        cases = (
            ('skip', '2020-03-02', 'missing_or_out_of_order_day_document', 'UNKNOWN'),
            ('skip', '2020-03-13', 'missing_or_out_of_order_day_document', '2020-03-12'),
            ('skip', '2020-03-31', 'missing_day_document', '2020-03-30'),
            ('alter', '2020-03-13', 'day_document_hash_mismatch', '2020-03-12'),
            ('raise', '2020-03-13', 'day_document_unavailable', '2020-03-12'),
        )
        for action, failed_day, reason, last in cases:
            with self.subTest(action=action, date=failed_day):
                calls = []

                class Spy:
                    INPUT_PINS = terms.INPUT_PINS

                    @staticmethod
                    def provide(slot, date, raw, expected):
                        calls.append(date)
                        return terms.provide(slot, date, raw, expected)

                def documents():
                    for day, raw in march.sources():
                        if day == failed_day:
                            if action == 'skip':
                                continue
                            if action == 'alter':
                                raw += b' '
                            if action == 'raise':
                                raise OSError('document unavailable')
                        yield day, raw

                with self.assertRaises(calendar.CalendarStop) as caught:
                    calendar.generate(ROOT, source_factory=documents, provider=Spy)
                error = caught.exception
                self.assertEqual((error.status, error.reason, error.date, error.last_document_date),
                                 ('STOP', reason, failed_day, last))
                self.assertNotIn(failed_day, calls)

    def test_extra_or_broken_tail_is_rejected_without_provider_call(self):
        from research.hq_reviews.r34 import march
        for action, reason in (('extra', 'unexpected_extra_day_document'),
                               ('raise', 'source_tail_unavailable')):
            with self.subTest(action=action):
                calls = []

                class Spy:
                    INPUT_PINS = terms.INPUT_PINS

                    @staticmethod
                    def provide(slot, date, raw, expected):
                        calls.append((date, slot['slot']))
                        return terms.provide(slot, date, raw, expected)

                def documents():
                    yield from march.sources()
                    if action == 'raise':
                        raise OSError('source tail unavailable')
                    yield '2020-03-02', b'not passed to provider'

                with self.assertRaises(calendar.CalendarStop) as caught:
                    calendar.generate(ROOT, source_factory=documents, provider=Spy)
                error = caught.exception
                self.assertEqual((error.status, error.reason, error.date, error.last_document_date),
                                 ('STOP', reason, 'AFTER_2020_03_31', '2020-03-31'))
                self.assertEqual(len(calls), 66)
                self.assertEqual(calls[-1], ('2020-03-31', '9'))

    def test_calendars_never_change_closed_account_or_queue(self):
        paths = [ROOT / f'research/hq_reviews/r34/inputs/{model}.{part}.json'
                 for model in 'HBM' for part in ('account', 'queue')]
        before = [p.read_bytes() for p in paths]
        calendar.generate(ROOT)
        self.assertEqual([p.read_bytes() for p in paths], before)


if __name__ == '__main__':
    unittest.main()
