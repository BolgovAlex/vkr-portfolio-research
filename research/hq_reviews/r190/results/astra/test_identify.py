"""Проверки рангов и границ допуска без задания потерь отдельных окон"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r190 import feed
from r190.results.astra.api import identify, study


class IdentificationTests(unittest.TestCase):
    def test_calendar_and_certificates(self):
        result = study()
        self.assertEqual(list(result), ["H", "B", "M", "E"])
        for book, r in result.items():
            with self.subTest(book=book), localcontext() as ctx:
                ctx.prec = 60
                k = int(book == "E")
                self.assertEqual((r["known"], r["total"], r["unknown"]), (259, 289, 30))
                self.assertEqual((r["above_25"], r["max_allowed"]), (k, 14))
                self.assertEqual((r["new_to_breach"], r["safe_to_pass"]), (15 - k, 16 + k))
                self.assertEqual((r["var_status"], r["es_status"]), ("UNKNOWN", "UNKNOWN"))
                self.assertEqual((r["es_low"], r["es_high"]), ("PASS", "BREACH"))
                self.assertEqual(r["es_no_new_excess"], "UNKNOWN" if k else "PASS")
                self.assertEqual(r["es_at_limit"], "BREACH" if k else "PASS")
                for field, count in (("lower_pct", k), ("upper_pct", k + 30)):
                    self.assertLess(abs(D(r[field]) * 289 - 100 * count), D("2e-10"))

                # Независимая сверка через число потерь не выше порога
                rank = (95 * 289 + 99) // 100
                self.assertEqual(259 - k + r["safe_to_pass"], rank)
                self.assertEqual(289 - k - r["new_to_breach"], rank - 1)
                for key, n in (("known_tail", 259), ("total_tail", 289)):
                    t = r[key]
                    self.assertEqual(20 * t["full_windows"] + t["part_twentieths"], n)
                    self.assertEqual(t["var_rank_desc"], n - (95 * n + 99) // 100 + 1)

    def test_one_confirmation_short(self):
        # Только счетчики, без моделирования дат или капитала
        for known, above, status, new, safe in (
            (275, 0, "PASS", None, 0),
            (274, 0, "UNKNOWN", 15, 1),
            (288, 14, "UNKNOWN", 1, 1),
            (289, 14, "PASS", None, 0),
            (288, 15, "BREACH", 0, None),
        ):
            risk = {"book": "H", "windows": known, "above_25": above}
            r = identify(risk, 289)
            self.assertEqual((r["var_status"], r["new_to_breach"], r["safe_to_pass"]),
                             (status, new, safe))

    def test_exact_five_percent(self):
        # Ровно 5% строгих превышений заполняют ES, но лежат за левым квантилем
        r = identify({"book": "E", "windows": 20, "above_25": 1}, 20)
        self.assertEqual((r["var_status"], r["es_status"]), ("PASS", "BREACH"))
        self.assertEqual(r["total_tail"]["var_rank_desc"], 2)
        self.assertEqual(r["total_tail"]["part_twentieths"], 0)

    def test_rounded_source(self):
        risk = feed.risks()["E"]
        saved = deepcopy(risk)
        self.assertEqual(identify(risk, 259)["es_status"], "PASS")
        self.assertEqual(identify(risk, 289)["es_status"], "UNKNOWN")
        self.assertEqual(saved, risk)
        for value, expected in (("24.999999", "PASS"), ("25.000000", "UNKNOWN"),
                                ("25.000001", "BREACH")):
            r = identify(dict(risk, es_pct=D(value)), 259)
            self.assertEqual(r["es_status"], expected)

    def test_stop(self):
        risk = feed.risks()["B"]
        for changes in ({"windows": 290}, {"above_25": -1}, {"above_25": True},
                        {"above_25": 260}, {"es_pct": D("NaN")}):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                identify(dict(risk, **changes), 289)


if __name__ == "__main__":
    unittest.main()
