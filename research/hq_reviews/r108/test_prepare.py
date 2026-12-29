import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

s = spec_from_file_location("prepare", Path(__file__).with_name("prepare.py"))
p = module_from_spec(s)
s.loader.exec_module(p)


class TestPublic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = p.read(p.REF / "current.csv")
        cls.base = p.read(p.HERE.parent / "r107/shared/breadth.csv")
        cls.g = p.read(p.REF / "groups.csv")
        cls.ch = p.read(p.REF / "changes.csv")
        cls.te = p.read(p.REF / "terminal.csv")

    def test_calendar(self):
        for k in ("signal", "return_month"):
            with self.assertRaisesRegex(ValueError, "STOP дата"):
                p.by_signal(
                    self.rows[:1],
                    [dict(self.base[0], **{k: self.base[1][k]})],
                    self.g[:12],
                )

    def test_unknown(self):
        for r in (dict(self.rows[0], status="UNKNOWN"), dict(self.rows[0], signed="")):
            with self.assertRaisesRegex(ValueError, "UNKNOWN"):
                p.count(r)

    def test_quote(self):
        r = self.rows[0]
        self.assertGreater(p.count(r)["signed"], int(r["full"]))
        with self.assertRaisesRegex(ValueError, "STOP котировки"):
            p.count(dict(r, signed="0"))

    def test_sizes(self):
        with self.assertRaisesRegex(ValueError, "STOP корзина"):
            p.by_signal(self.rows, self.base, self.g[1:])

    def test_prefix(self):
        x = p.by_signal(self.rows[:1], self.base[:1], self.g[:12])
        self.assertEqual(p.by_signal(self.rows[:2], self.base[:2], self.g[:24])[:1], x)

    def test_no_future_flow(self):
        with self.assertRaisesRegex(ValueError, "STOP пара"):
            p.check_pairs(self.rows, self.ch[1:], self.te)

    def test_lost(self):
        with self.assertRaisesRegex(ValueError, "STOP переход"):
            p.check_pairs(
                self.rows, [dict(self.ch[0], absent="0")] + self.ch[1:], self.te
            )

    def test_terminal(self):
        with self.assertRaisesRegex(ValueError, "STOP вложение"):
            p.check_pairs(
                self.rows, self.ch, [dict(self.te[0], kept="0")] + self.te[1:]
            )
