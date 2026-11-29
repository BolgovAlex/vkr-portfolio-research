from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from tools.repro import audit_s02_2026_public_window as audit


class PublicWindowCalendarTest(TestCase):
    def test_includes_the_last_completed_month_at_the_data_cutoff(self):
        cases = (
            ("2026-10-30", "2026-10-30", 10),
            ("2026-11-13", "2026-10-30", 10),
            ("2026-11-27", "2026-10-30", 10),
            ("2026-11-30", "2026-11-30", 11),
        )
        for archive_end, expected_last, expected_months in cases:
            with self.subTest(archive_end=archive_end), patch.object(audit, "END", pd.Timestamp(archive_end)):
                schedule, signals = audit.calendar()
                self.assertEqual(schedule.index[-1], pd.Timestamp(archive_end))
                self.assertEqual(signals[-1], pd.Timestamp(expected_last))
                self.assertEqual(len(signals), expected_months)
                self.assertTrue(signals.isin(schedule.index).all())
