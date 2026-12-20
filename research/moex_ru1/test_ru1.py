"""Проверка календаря, деления на лоты не предполагается"""

import importlib.util
import itertools
import unittest
from fractions import Fraction as Q
from pathlib import Path
from tempfile import TemporaryDirectory

here = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ru1", here / "run.py")
ru = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ru)


class Tests(unittest.TestCase):
    def test_limit_corner(self):
        for v in itertools.product((Q(9, 10), Q(11, 10)), repeat=10):
            nav, w, u, a, b = ru.valuation(v, ru.GUARD)
            self.assertEqual((a, b), (0, 0))
            self.assertLessEqual(w, Q(4, 5))
            self.assertGreaterEqual((Q(1, 10) - u) * nav, Q(19, 2550))
        v = [Q(11, 10)] * 10
        self.assertEqual(ru.valuation(v, ru.GUARD)[1], Q(4, 5))
        v[0] += Q(1, 10**18)
        self.assertEqual(ru.valuation(v, ru.GUARD)[3], 1)

    def test_single_issue(self):
        # При снижении остальных бумаг первым срабатывает лимит бумаги
        z = ru.valuation([Q(13, 10)] + [Q(9, 10)] * 9, ru.GUARD)
        self.assertEqual(z[3:], (0, 1))

    def test_bad_metadata(self):
        raw = {"BOARDID": "TQBR", "CURRENCYID": "SUR", "TRADINGSESSION": "3", "TRADEDATE": "2021-12-30"}
        self.assertTrue(ru.selected(raw))
        for field, value in (
            ("BOARDID", "TQNE"),
            ("CURRENCYID", "USD"),
            ("TRADINGSESSION", "1"),
            ("TRADEDATE", "2022-01-03"),
            ("TRADEDATE", "2019-09-30"),
        ):
            self.assertFalse(ru.selected({**raw, field: value}))
        for raw in ("0", "", "NaN", "-1"):
            self.assertIsNone(ru.positive(raw))

    def test_rank_never_uses_anchor_or_next(self):
        days = list(range(20))
        panel = {(d, k): {"VALUE": Q(2)} for d in days for k in ru.CANDIDATES}
        last = ru.CANDIDATES[-1]
        panel[20, last] = {"VALUE": Q(10**10)}
        panel[21, last] = {"VALUE": Q(10**20)}
        self.assertEqual(ru.basket(panel, days), sorted(ru.CANDIDATES)[:10])
        for d in days[:10]:
            panel[d, last]["VALUE"] = Q(3)
        self.assertEqual(ru.basket(panel, days)[0], last)
        del panel[0, last]
        self.assertEqual(ru.basket(panel, days), [])

    def test_gap_cannot_reselect_or_carry_forward(self):
        names = list(ru.CANDIDATES[:10])
        f = ru.PRICE[0]
        panel = {(d, k): {f: Q(1)} for d in range(3) for k in names}
        del panel[1, names[0]]
        rows = ru.evaluate("a", 0, [1, 2], names, panel, f)
        self.assertEqual([r["status"] for r in rows], ["UNKNOWN", "OK"])
        self.assertIsNone(rows[0]["buffer_nav"])
        a = ru.window(rows, "buffer")
        self.assertEqual((a["any_low"], a["any_high"]), (0, 1))
        del panel[0, names[0]]
        b = ru.window(ru.evaluate("a", 0, [1, 2], names, panel, f), "base")
        self.assertEqual((b["known_days"], b["any_low"], b["any_high"]), (0, 0, 1))
        panel[0, names[0]] = {f: Q(1)}
        panel[2, names[0]] = {f: Q(2)}
        c = ru.window(ru.evaluate("a", 0, [1, 2], names, panel, f), "buffer")
        self.assertEqual((c["any_low"], c["any_high"]), (1, 1))

    def test_pin(self):
        with TemporaryDirectory() as tmp:
            wrong = Path(tmp) / "market_history.csv"
            wrong.write_text("changed")
            with self.assertRaises(ValueError):
                list(ru.source(wrong.parent, wrong.name))


if __name__ == "__main__":
    unittest.main()
