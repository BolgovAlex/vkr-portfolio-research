"""Проверка общей сборки и границ чтения Terra B"""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(HERE))
import calendar_audit as calendar
import evidence
import run


class DeliveryTests(unittest.TestCase):
    def test_build_uses_only_permitted_data_and_own_modules(self):
        used = []
        original = Path.read_bytes

        def recorded(path):
            absolute = path.resolve()
            if absolute.is_relative_to(ROOT):
                used.append(absolute.relative_to(ROOT).as_posix())
            return original(path)

        with patch.object(Path, 'read_bytes', recorded):
            result = run.calculate(ROOT)
        expected = set(calendar.INPUT_PINS) | set(evidence.INPUT_PINS) | {
            'research/hq_reviews/r36/results/terra_b/calendar_audit.py',
            'research/hq_reviews/r36/results/terra_b/evidence.py',
        }
        self.assertEqual(set(used), expected)
        self.assertEqual({row['path'] for row in result['input_versions']},
                         set(calendar.INPUT_PINS) | set(evidence.INPUT_PINS))

    def test_summary_separates_events_from_books(self):
        result = run.calculate(ROOT)
        summary = {r['category']: r['count'] for r in result['summary']}
        self.assertEqual([summary[x] for x in ('ON_SESSION', 'BETWEEN_SESSIONS', 'OUTSIDE_WINDOW', 'UNKNOWN')],
                         [121, 4, 13, 13])
        self.assertEqual((summary['OPEN_RIGHT_RECORDS_2020_02_28'], summary['OPEN_RIGHT_BETWEEN_SESSIONS']),
                         (18, 3))
        self.assertEqual(summary['UNKNOWN_PLAN_EVENTS_WITH_D20_MATCH'], 3)
        self.assertEqual(summary['D20_MATCHED_DISTINCT_SELECTED_EVENTS'], 6)
        self.assertEqual(len(result['unresolved']), 1)

    def test_boundaries_do_not_roll_the_date(self):
        result = run.calculate(ROOT)
        bounds = {r['case']: r for r in result['boundaries']}
        self.assertEqual(bounds['FE_WEEKEND']['planned_date'], '2020-03-01')
        self.assertEqual((bounds['FE_WEEKEND']['previous_session'], bounds['FE_WEEKEND']['next_session']),
                         ('2020-02-28', '2020-03-02'))
        self.assertEqual((bounds['AFTER_WINDOW']['calendar_class'], bounds['AFTER_WINDOW']['next_session']),
                         ('OUTSIDE_WINDOW', 'NOT_LOOKED_UP'))
        self.assertEqual(bounds['UNKNOWN_PLAN']['next_session'], 'UNKNOWN')

    def test_missing_d20_stops_before_writing_any_output(self):
        original = Path.read_bytes
        target = (ROOT / evidence.D20).resolve()

        def missing(path):
            if path.resolve() == target:
                raise FileNotFoundError('missing d20')
            return original(path)

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'out'
            with patch.object(Path, 'read_bytes', missing):
                with self.assertRaisesRegex(ValueError, 'input_unavailable'):
                    run.main(ROOT, output)
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
