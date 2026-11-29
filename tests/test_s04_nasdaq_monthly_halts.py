from datetime import datetime
import unittest

from tools.repro.audit_s04_nasdaq_monthly_halts import Halt, matched_kept_intervals


DAY = '2021-11-26'


class NasdaqHaltBoundaryTests(unittest.TestCase):
    sessions = {DAY: (datetime.fromisoformat(f'{DAY}T09:30:00'), datetime.fromisoformat(f'{DAY}T13:00:00'))}
    keys = {symbol: [(DAY, 'CUSIP.' + symbol)] for symbol in ('OPEN', 'CLOSE', 'RESUME', 'UNKNOWN')}

    def test_early_close_and_half_open_intervals(self):
        events = {
            Halt('OPEN', 'Q', 'T1', '2021-11-24', '16:00:00', DAY, '09:35:00'): {DAY},
            Halt('CLOSE', 'Q', 'T1', DAY, '13:00:00', DAY, '13:10:00'): {DAY},
            Halt('RESUME', 'Q', 'T1', DAY, '09:00:00', DAY, '09:30:00'): {DAY},
        }

        matches, unresolved = matched_kept_intervals(events, self.keys, self.sessions)

        self.assertEqual(unresolved, [])
        self.assertEqual({row['symbol']: (row['blocks_open'], row['blocks_close']) for row in matches}, {
            'OPEN': (True, False),
            'CLOSE': (False, True),
        })

    def test_missing_resumption_is_reported_without_imputing_a_boundary(self):
        event = Halt('UNKNOWN', 'Q', 'T1', DAY, '09:00:00', '', '')

        matches, unresolved = matched_kept_intervals({event: {DAY}}, self.keys, self.sessions)

        self.assertEqual(matches, [])
        self.assertEqual([(row['session'], row['security_id']) for row in unresolved], [
            (DAY, 'CUSIP.UNKNOWN'),
        ])

    def test_conflicting_resumptions_do_not_confirm_the_close(self):
        first = Halt('CLOSE', 'Q', 'T1', DAY, '12:15:00', DAY, '12:55:00')
        second = Halt('CLOSE', 'Q', 'T1', DAY, '12:15:00', DAY, '13:05:00')

        matches, unresolved = matched_kept_intervals({first: {DAY}, second: {DAY}}, self.keys, self.sessions)

        self.assertEqual(matches, [])
        self.assertEqual([row['reason_unresolved'] for row in unresolved], ['conflicting_resumption'] * 2)


if __name__ == '__main__':
    unittest.main()
