"""Сверки открытых таблиц без чтения пакета решений"""

import csv
import json
import sys
import unittest
from collections import Counter
from itertools import groupby
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r133 import feed
from r133.results.astra import report

OUT = Path(__file__).resolve().parent / "output"


def table(name):
    with (OUT / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@unittest.skipUnless((OUT / "summary.json").exists(), "Для готового выпуска")
class Published(unittest.TestCase):
    def test_signals(self):
        rows = table("signals")
        self.assertEqual(list(rows[0]), ["day", "book", "ready", "eligible", "positive", "prior"])
        self.assertEqual([(r["day"],r["book"]) for r in rows],
                         [(d,b) for d in feed.DAYS for b in "HBME"])
        self.assertFalse(b"\r" in (OUT / "signals.csv").read_bytes())
        for r in rows:
            self.assertIn(r["prior"], ("STRICT", "FLAT"))
            n, k = int(r["eligible"]), int(r["positive"])
            self.assertTrue(0 <= k <= n <= 16)
            self.assertEqual(int(r["ready"]), int(n >= 8))
            self.assertEqual(bool(k), bool(n))
        self.assertEqual(sum(r["ready"] == "1" for r in rows), 4*235)

    def test_overlap(self):
        rows = table("admission")
        counts = Counter()
        for row in rows:
            j = int(row["size"]) >= 8 and int(row["common"]) >= 36
            b = int(row["good"]) >= 36
            counts[j,b] += 1
            self.assertEqual(j and b, bool(int(row["ready"])))
        self.assertEqual(counts, {(True,True):235,(True,False):2,(False,True):29,(False,False):34})
        denied = [list(g) for k,g in groupby(rows, lambda r:r["ready"]) if k == "0"]
        self.assertEqual(list(map(len,denied)), [63,1,1])
        self.assertEqual(sum(r["size"]=="0" for r in denied[0]), 51)
        self.assertEqual([int(r["months"]) for r in table("phases")], [27,24,10,2])

    def test_year_boundaries(self):
        counts, years = table("admission"), table("years")
        self.assertEqual(len(years), 25)
        for row in years:
            twelve = [d for d in counts if d["end"][:4]==row["year"]]
            self.assertEqual(len(twelve), 12)
            active = [d for d in twelve if d["ready"] == "1"]
            self.assertEqual(row["first_ready"], active[0]["day"] if active else "NONE")
            self.assertEqual(int(row["common_used"]), sum(int(d["common"]) for d in active))
            self.assertEqual(int(row["good_used"]), sum(int(d["good"]) for d in active))
            self.assertEqual(12-len(active), sum(int(row[k]) for k in ("both","j16_only","b_only")))
        horizon = table("horizon")
        for field, n in (("signals",300),("pair_ends",359),("active",235),("full_active",18)):
            self.assertEqual(sum(int(y[field]) for y in horizon), n)

    def test_text_and_reversal(self):
        s = json.loads((OUT / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(s["status"], "COMPLETE")
        self.assertEqual((s["training_calls"],s["solve_calls"],s["outcomes_read"]), (0,0,0))
        self.assertEqual((OUT / "section.md").read_text(encoding="utf-8"), report.section(s).strip()+"\n")
        rows = table("capital")
        for row in rows:
            self.assertEqual(row["order"], " > ".join(sorted("HBME", key=lambda b:-float(row[b]))))
            self.assertAlmostEqual(float(row["H"])-float(row["M"]), float(row["H_minus_M"]))
        self.assertEqual([r["order"][0] for r in rows], list("HMEHHH"))
        self.assertEqual(s["prior_evidence"]["scored"], 3734)
