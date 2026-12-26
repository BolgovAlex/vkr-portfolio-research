"""Авторские проверки автономного интерфейса и доступного префикса"""

import csv
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r54.results.sol_4.bridge import SCOPE, UNIVERSE_FIELDS, VERSION_FIELDS, quotes, selected_versions


def write(folder, name, fields, rows):
    with (folder / name).open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def sid(tick):
    return f'ISSUE{tick:02}'


def version(tick, *, revised=True):
    return dict(session='S', security_id=sid(tick), version=2 if revised else 1,
                available_tick=tick if revised else 0, cents=101 if revised else 100, scope=SCOPE)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        rows = [dict(security_id=sid(t), correction_tick=t if t <= 19 else '',
                     need_price='YES' if t <= 19 else 'NO', need_events='YES', scope=SCOPE) for t in range(1, 25)]
        write(self.folder, 'universe.csv', UNIVERSE_FIELDS, rows)
        self.initial = [version(t, revised=False) for t in range(1, 20)]
        self.future = [version(t) for t in range(19, 0, -1)]

    def set_versions(self, rows):
        write(self.folder, 'versions.csv', VERSION_FIELDS, rows)

    def test_out_of_order_file_gives_the_last_available_version(self):
        self.set_versions(self.future + self.initial)
        result = quotes(self.folder, 4)
        self.assertEqual(len(result), 19)
        self.assertEqual(result[sid(4)], 101)
        self.assertEqual(result[sid(5)], 100)
        self.set_versions(list(reversed(self.future + self.initial)))
        self.assertEqual(quotes(self.folder, 4), result)

    def test_physical_prefix_and_missing_due_revision(self):
        self.set_versions(self.initial + [version(1), version(2)])
        self.assertEqual(selected_versions(self.folder, 2)[sid(2)], {'version': 2, 'available_tick': 2, 'cents': 101})
        with self.assertRaisesRegex(ValueError, 'ISSUE03.*missing required version 2'):
            quotes(self.folder, 3)

    def test_duplicate_future_payload_does_not_change_prefix(self):
        self.set_versions(self.future + [version(6)] + self.initial)
        self.assertEqual(quotes(self.folder, 5)[sid(6)], 100)
        with self.assertRaisesRegex(ValueError, 'ISSUE06.*duplicate version 2'):
            quotes(self.folder, 6)

    def test_two_versions_at_the_same_tick_are_ambiguous(self):
        self.set_versions(self.initial + [{**version(1), 'version': 3}, version(1)])
        with self.assertRaisesRegex(ValueError, 'ISSUE01.*ambiguous publication time'):
            quotes(self.folder, 1)

    def test_missing_initial_row_and_invalid_tick(self):
        self.set_versions(self.initial[1:])
        with self.assertRaisesRegex(ValueError, 'ISSUE01.*missing required version 1'):
            quotes(self.folder, 0)
        with patch.object(Path, 'open', side_effect=AssertionError('unexpected I/O')):
            for value in (True, -1, 20, '5'):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'tick'):
                    quotes(self.folder, value)

    def test_module_can_be_loaded_by_file_without_reading_inputs(self):
        spec = importlib.util.spec_from_file_location('r54_sol_4_hq', Path(__file__).with_name('bridge.py'))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.object(Path, 'open', side_effect=AssertionError('unexpected I/O')):
            spec.loader.exec_module(module)
        self.assertTrue(callable(module.quotes))


if __name__ == '__main__':
    unittest.main()
