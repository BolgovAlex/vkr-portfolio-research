"""Связи между опубликованными таблицами без обращения к частным входам"""

import csv
import json
import math
import unittest
from pathlib import Path

OUT = Path(__file__).with_name("output")


def rows(table):
    with (OUT / (table + ".csv")).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@unittest.skipUnless((OUT / "summary.json").is_file(), "До первой публикации")
class Publication(unittest.TestCase):
    def test_quality(self):
        records = rows("quality")
        by_key = {(r["period"], r["weight"], r["level"]): r for r in records}
        self.assertEqual(len(records), 3 * 3 * (9 + 3))
        self.assertEqual(len(records), len(by_key))
        for r in records:
            a, b, mid = (float(r[k]) for k in ("H_bp", "B_bp", "MID_bp"))
            self.assertAlmostEqual(float(r["B_minus_H_bp"]), b - a)
            self.assertAlmostEqual(float(r["half_saving_bp"]), (a + b)/2 - mid)
            self.assertLessEqual(mid, (a + b)/2 + 1e-10)
            p, w = r["period"], r["weight"]
            if r["level"] == "NINE":
                for field in ("H_bp", "B_bp", "MID_bp"):
                    self.assertAlmostEqual(float(r[field]),
                        (float(by_key[p,w,"THREE"][field]) +
                         2 * float(by_key[p,w,"OTHER_SIX"][field]))/3)
        for ref in rows("reference"):
            self.assertLess(float(ref["max_error"]), 1e-8)
            if ref["mode"] == "MONTH":
                level = "THREE" if ref["q"] == "MEAN" else ref["q"]
                for field in ("H_bp", "B_bp"):
                    self.assertAlmostEqual(float(ref[field]), float(by_key["ALL","EQUAL",level][field]))

    def test_denominators(self):
        summary = json.loads((OUT / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "COMPLETE")
        masses = {(r["period"], r["weight"]): r for r in rows("mass")}
        self.assertEqual(summary["scope"]["evaluated"], int(masses["STRICT","EQUAL"]["used"]))
        for r in rows("quality"):
            m = masses[r["period"], r["weight"]]
            self.assertEqual(r["months"], m["used"])
            self.assertEqual(int(m["ready"]), int(m["used"]) + int(m["unknown_dates"]))
            self.assertAlmostEqual(float(m["total_mass"]), float(m["known_mass"]) + float(m["unknown_mass"]))
        for r in rows("directions"):
            labels = ("B", "H", "tie")
            n = sum(int(r[f"{x}_{y}"]) for x in labels for y in labels)
            self.assertEqual(n, int(r["paired"]))
            self.assertEqual(n + int(r["unknown"]), int(r["ready"]))
        for r in rows("ranks"):
            self.assertEqual(int(r["paired"]) + int(r["constant"]), int(r["complete"]))
            self.assertEqual(int(r["incomplete"]) + int(r["complete"]), int(r["ready"]))

    def test_capital(self):
        strict, late, full = rows("capital")
        self.assertEqual(int(full["months"]), int(strict["months"]) + int(late["months"]))
        self.assertEqual(full["basis"], "FLAT")
        self.assertEqual(strict["basis"], "STRICT")
        field = "interval_relative_log_bp"
        self.assertAlmostEqual(float(full[field]), float(strict[field]) + float(late[field]))
        for r in (strict, full):
            h, b = float(r["H_usd"]), float(r["B_usd"])
            self.assertAlmostEqual(float(r["B_minus_H_usd"]), b - h)
            self.assertAlmostEqual(float(r[field]), 10000 * math.log(b / h))
