"""Целостность агрегатов и разделение по времени"""

import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location("prepare", Path(__file__).with_name("prepare.py"))
p = module_from_spec(spec)
spec.loader.exec_module(p)


class Counts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = p.read(p.REF / "current.csv")
        cls.base = p.read(p.HERE.parent / "r106/shared/coverage.csv")
        cls.table = p.by_signal(cls.raw, cls.base)
        cls.after = p.read(p.REF / "terminal.csv")
        cls.changes = p.read(p.REF / "changes.csv")
        cls.windows = p.read(p.REF / "windows.csv")

    def test_prefix(self):
        for size in (1, 39, 300, 599):
            self.assertEqual(
                p.by_signal(self.raw[:size], self.base[:size]), self.table[:size]
            )
        self.assertNotIn("last1", self.table[0])
        self.assertNotIn("lost1", self.table[0])

    def test_missing(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN n62"):
            p.by_signal([self.raw[0] | {"n62": ""}], self.base[:1])

    def test_month(self):
        with self.assertRaisesRegex(ValueError, "alignment"):
            p.by_signal(self.raw[:1], self.base[1:2])

    def test_date_end(self):
        with self.assertRaises(ValueError):
            p.check_ex_post(self.table, self.changes, self.after[:-1], self.windows)
        with self.assertRaisesRegex(ValueError, "end"):
            p.check_ex_post(
                self.table,
                self.changes,
                self.after,
                self.windows[:-1] + [self.windows[-1] | {"always": "9999999"}],
            )

    def test_conservation(self):
        with self.assertRaisesRegex(ValueError, "flow"):
            p.check_ex_post(
                self.table,
                [self.changes[0] | {"retained": "0"}, *self.changes[1:]],
                self.after,
                self.windows,
            )

    def test_survivors(self):
        with self.assertRaisesRegex(ValueError, "terminal"):
            p.check_ex_post(
                self.table,
                self.changes,
                [self.after[0] | {"last1": "999999"}, *self.after[1:]],
                self.windows,
            )
