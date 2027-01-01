"""Проверка хвоста на опубликованных окнах и на точной границе массы"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r189 import feed
from r189.results.astra import api


class TailTests(unittest.TestCase):
    def test_published_paths(self):
        windows = feed.windows()
        for book, rows in feed.paths().items():
            with self.subTest(book=book), localcontext() as ctx:
                ctx.prec = 60
                saved = deepcopy((rows, windows))
                result = api.tail(rows, windows)
                self.assertEqual((rows, windows), saved)
                # Независимая сверка по 25 точкам без индексов дневного календаря
                v = [cast(D, r["nav_usd"]) for r in rows if r["point"] is not None]
                losses = [100 * (1 - b / a) for a, b in zip(v, v[12:])]
                self.assertEqual(result["losses_pct"], [format(x, ".12f") for x in losses])
                self.assertEqual(result["book"], book)
                self.assertEqual(result["adaptive_var"], "UNKNOWN")
                self.assertEqual(result["worst_window"], 9)
                self.assertEqual(result["positive_count"], 2 if book in ("H", "M1") else 0)
                for key, sample in (("", losses), ("boundary_", [losses[0], losses[12]])):
                    x, y = sorted(sample, reverse=True)[:2]
                    self.assertEqual(result[key + "over25_count"], 0)
                    self.assertEqual(result[key + "worst_count"], 1)
                    self.assertEqual(result[key + "first_contribution_pp"], format(x, ".12f"))
                    for stat in ("var", "es"):
                        field = stat + "95_pct"
                        self.assertEqual(result[key + field], format(x, ".12f"))
                        rest = result[key + "without_one"]
                        self.assertEqual(rest[field], format(y, ".12f"))
                        self.assertEqual(rest[stat + "_drop_pp"], format(x - y, ".12f"))
                self.assertEqual(result["boundary_positive_count"], 0)
                self.assertEqual(result["boundary_worst_window"], 12)
                if book == "H":
                    self.assertEqual(result["var95_pct"], "4.844166527965")
                    self.assertEqual(result["without_one"]["var95_pct"], "0.160342155487")
                    self.assertEqual(result["boundary_es95_pct"], "-4.896202116006")

    def test_exact_five_percent_and_split_atom(self):
        with localcontext() as ctx:
            ctx.prec = 60
            for n, expected in ((19, (18, 18)), (20, (-3, 18)), (21, (-3, 17))):
                losses = {i: D(18 if i == 0 else -3) for i in range(n)}
                self.assertEqual(api._risk(losses)[1:], expected)

    def test_tied_negative_maximum(self):
        with localcontext() as ctx:
            ctx.prec = 60
            s = api._sample({4: D(-1), 2: D(-1), 0: D(-8)})
            self.assertEqual((s["worst_window"], s["worst_count"]), (2, 2))
            self.assertEqual(s["without_one"]["worst_window"], 4)
            self.assertEqual(D(s["without_one"]["es_drop_pp"]), 0)
            self.assertEqual(D(s["es95_pct"]), -1)
            self.assertEqual(s["positive_count"], 0)

    def test_strict_counts_before_rounding(self):
        with localcontext() as ctx:
            ctx.prec = 60
            f = api._frequencies({0: D(0), 1: D("1e-20"), 2: D(25), 3: D("25.00000000000000001")})
            self.assertEqual((f["positive_count"], f["over25_count"]), (3, 1))

    def test_stop_on_bad_base_or_calendar(self):
        rows, windows = feed.paths()["H"], feed.windows()
        with self.assertRaisesRegex(ValueError, "^STOP H window 0"):
            api.tail(rows, [dict(windows[0], lo=0)] + windows[1:])
        for changes in (
            {"nav_usd": D(0)},
            {"cash_usd": cast(D, rows[1]["cash_usd"]) + D(".01")},
            {"date": rows[0]["date"]},
        ):
            with self.assertRaisesRegex(ValueError, "^STOP H row 1"):
                api.tail([rows[0], dict(rows[1], **changes)] + rows[2:], windows)


if __name__ == "__main__":
    unittest.main()
