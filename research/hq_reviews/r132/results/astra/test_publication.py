"""Сверка публичных таблиц без чтения записей и без solve"""

import csv
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r132.results.astra import chapter

OUT = Path(__file__).resolve().parent / "output"
ENDS = ("2019-06-28", "2021-12-31")


def read(name):
    with (OUT / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@unittest.skipUnless((OUT / "summary.json").is_file(), "Только после публикации результатов")
class Release(unittest.TestCase):
    def test_control(self):
        rows = read("control.csv")
        self.assertEqual(list(rows[0]), ["book", "end", "months", "nav", "substitutions"])
        expected = json.loads((OUT.parents[3] / "r131/acceptance/output/summary.json").read_text())
        self.assertEqual([(r["book"], r["end"]) for r in rows], [(b,e) for e in ENDS for b in "HBME"])
        for row in rows:
            area = "strict" if row["end"] == ENDS[0] else "flat"
            ref = expected[area]["books"][row["book"]]
            self.assertEqual(float(row["nav"]), ref["nav"])
            self.assertEqual(int(row["months"]), ref["months"])
            self.assertEqual(int(row["substitutions"]), ref["substitutions"])

    def test_denominators(self):
        daily = read("calendar.csv")
        self.assertEqual(len(daily), 2400)
        self.assertEqual(len({(r["version"], r["day"], r["book"]) for r in daily}), 2400)
        books = read("books.csv")
        self.assertEqual(len(books), 16)
        for book in books:
            history = [r for r in daily if r["version"] == book["version"]
                       and r["book"] == book["book"] and r["end"] <= book["end"]]
            self.assertEqual(len(history), int(book["months"]))
            for label, field in (("ready","ready"), ("substitutions","substituted"),
                                 ("changed","changed"), ("targets","targets")):
                self.assertEqual(sum(int(r[field]) for r in history), int(book[label]))
            first = next((r["day"] for r in history if int(r["changed"])), "NONE")
            self.assertEqual(first, book["first_difference"])
            self.assertEqual(history[-1]["status"], book["status"])
            self.assertEqual(sum(r["status"] == "STOP" for r in history), 0)
        for row in read("scenarios.csv"):
            self.assertEqual(int(row["changed"]), int(row["up"]) + int(row["down"]))
            self.assertAlmostEqual(int(row["changed"])/int(row["cells"]), float(row["changed_share"]))
            self.assertLessEqual(int(row["comparable"]), int(row["pairs"]))

    def test_six_pairs_from_nav(self):
        nav = {(r["version"], r["book"], r["end"]):Decimal(r["nav"]) for r in read("books.csv")}
        pairs = read("pairs.csv")
        self.assertEqual([r["pair"] for r in pairs], ["B/H","M/H","E/H","B/M","B/E","M/E"]*2)
        for r in pairs:
            a, b = r["pair"].split("/")
            def difference(v):
                return float(10000 * (nav[v,a,r["end"]].ln() - nav[v,b,r["end"]].ln()))
            base, alt = difference("R131"), difference("LIMIT")
            for key, value in (("control_bp", base), ("limited_bp", alt), ("effect_bp", alt-base)):
                self.assertAlmostEqual(float(r[key]), value, delta=1e-10)
            self.assertEqual(int(r["reversed"]), int(min(base,alt) < -.0001 and max(base,alt) > .0001))

    def test_certificates_and_text(self):
        summary = json.loads((OUT / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["training"], summary["control_calls"], summary["calls"]), (0,0,705))
        gaps = read("gaps.csv")
        self.assertEqual(len(gaps), 1410)
        for version in ("LIMIT","R131"):
            for name in "HBM":
                g = [float(r["gap"]) for r in gaps if r["version"] == version and r["book"] == name]
                self.assertEqual(len(g), 235)
                self.assertTrue(all(0 <= v <= 1e-7 for v in g))
                book = next(r for r in summary["books"] if r["version"] == version
                            and r["book"] == name and r["months"] == 300)
                self.assertEqual(max(g), book["gap"])
        self.assertEqual(chapter.render(summary).strip()+"\n", (OUT / "section.md").read_text(encoding="utf-8"))
