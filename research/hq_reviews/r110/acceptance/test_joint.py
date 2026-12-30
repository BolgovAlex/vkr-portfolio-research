"""Проверки на границах между пятью частями программы."""

import csv
from fractions import Fraction
import gzip
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint
from joint import p


class Cases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = p.Panel(599)

    def test_confirmed(self):
        item = self.panel.row("X00", 299, 60, 302)
        self.assertEqual(item[1], Fraction(7, 50))
        self.assertEqual(item[0], self.panel.row("X00", 299, 60, 301)[0])
        self.assertIsNone(self.panel.row("X00", 299, 60, 301)[1])

    def test_physical_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / "early.csv.gz"
            with (
                gzip.open(target, "wt", newline="") as out,
                gzip.open(joint.SHARED / "tape.csv.gz", "rt", newline="") as src,
            ):
                rows = csv.DictReader(src)
                writer = csv.DictWriter(out, fieldnames=rows.fieldnames)
                writer.writeheader()
                writer.writerows(x for x in rows if int(x["published"]) <= 301)
            short = p.Panel(301, target)
            for k in p.CODES:
                for h in joint.H:
                    self.assertEqual(
                        short.row(k, 299, h, 301), self.panel.row(k, 299, h, 301)
                    )
            with self.assertRaises(ValueError):
                short.row("X00", 299, 60, 302)

    def test_correction(self):
        self.assertNotEqual(
            self.panel.ret("X11", 296, 296), self.panel.ret("X11", 296, 298)
        )
        a = self.panel.row("X11", 296, 12, 296)
        b = self.panel.row("X11", 296, 12, 299)
        self.assertEqual(a[0], b[0])

    def test_exit(self):
        self.assertEqual(self.panel.ret("X15", 399, 399), -1)
        self.assertIsNone(self.panel.ret("X16", 423, 599))
        self.assertIsNone(self.panel.ret("X14", 281, 282))
        self.assertEqual(self.panel.ret("X14", 281, 283), Fraction(209, 3041))

    def test_no_retroactive_feature(self):
        self.assertIsNone(self.panel.row("X10", 122, 12, 599))
        self.assertIsNotNone(self.panel.ret("X10", 122, 599))

    def test_missing_eligibility(self):
        observed = p.versions.pick(self.panel.book, "Q", "X00", 299, 299)
        with patch.object(
            p.versions, "pick", return_value=dict(observed, eligible=None)
        ):
            with self.assertRaises(ValueError):
                self.panel.row("X00", 299, 60, 299)
        with patch.object(p.versions, "pick", return_value=dict(observed, price=None)):
            self.assertEqual(self.panel.member("X00", 299), 1)
        with patch.object(p.versions, "pick", return_value=None):
            self.assertIsNone(self.panel.member("X00", 299))

    def test_not_tradable(self):
        self.assertEqual(self.panel.member("X08", 160), 0)
        self.assertIsNotNone(self.panel.ret("X08", 160, 160))
        self.assertIsNone(self.panel.row("X08", 160, 12, 599))

    def test_width(self):
        f = [5, 4, 4, 5]
        k = [3, 3, 3]
        c = p.spans(f, k, 2)[2]
        j = p.spans(f, k, 3)[3]
        self.assertEqual(c, (2, 3))
        self.assertEqual(joint.ranges(4, 3, 1, c, j), (1, 3))
        with self.assertRaises(ValueError):
            joint.ranges(4, 3, 1, c, (2, 3))

    def test_gap(self):
        self.assertEqual(
            p.spans([4, None, 4, 5], [None, None, 2], 1), [None, None, None, (2, 2)]
        )
        self.assertEqual(joint.ranges(5, None, None, (2, 2), None), (None, None))

    def test_missing_session(self):
        source = list(joint.read(joint.SHARED / "series.csv"))
        source[200].update(status="UNKNOWN", f="")
        support = joint.table("sol_4", "support", 600, "t")
        spans = joint.table("sol_1", "spans", 1800, "t", "h")
        train = joint.table("sol_1", "training", 600, "u")
        support[200,]["f"] = ""
        for i in (199, 200):
            source[i].update(k="", no_next="", exit_positive="")
            support[i,].update(
                k="", positive="", missing="", exit_positive="", other_positive=""
            )
        for h in joint.H:
            for i in range(200, 201 + h):
                spans[i, h].update(low="", high="")
        for i in range(200, 321):
            train[i,].update(train_current_low="", train_current_high="")
            if i > 200:
                train[i,].update(train_only_low="", train_only_high="")
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            with (
                patch.object(joint, "read", return_value=source),
                patch.object(joint, "table", side_effect=[spans, support, train]),
            ):
                joint.history(dest)
            data = {
                (int(r["t"]), int(r["h"])): r for r in joint.read(dest / "history.csv")
            }
        for h in joint.H:
            self.assertTrue(data[199, h]["low"])
            self.assertEqual(data[199, h]["with_price_low"], "")
            self.assertEqual(data[200 + h, h]["high"], "")
            self.assertTrue(data[201 + h, h]["high"])

    def test_last(self):
        self.assertIsNone(self.panel.row("X00", 599, 60, 599)[1])
        self.assertIsNone(self.panel.ret("X00", 300, 299))
