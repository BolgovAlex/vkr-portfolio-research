import csv
import importlib.util
import io
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


p = load("prepare")
prefix = load("prefix")


class Prep(unittest.TestCase):
    def test_calendar(self):
        rows = list(p.axis())
        self.assertEqual(len(set(x[0] for x in rows)), 600)
        for col, years in enumerate([25, 35, 40, 50], 2):
            window = [r for r in rows if r[col]]
            self.assertEqual(len(window), years * 12)
            self.assertEqual(window[0][:2], (f"{2021 - years}-12", f"{2022 - years}-01"))
            self.assertEqual(window[-1][:2], ("2021-11", "2021-12"))
            self.assertEqual(sum(r[0] >= "2000-01" for r in window), 263)
            self.assertEqual([x[1] for x in window[:-1]], [x[0] for x in window[1:]])

    def test_prefix(self):
        data = (p.HERE / "reference/cohorts.csv").read_bytes()
        src = io.BytesIO(data + b"forbidden\n")
        with tempfile.TemporaryDirectory() as work:
            dest = Path(work) / "copy"
            prefix.project(src, dest)
            self.assertEqual((dest / "cohorts.csv").read_bytes(), data)
            self.assertEqual(src.tell(), len(data))
            for bad in (
                data.replace(b"development", b"blocked", 1),
                data.replace(b"2000-03", b"2000-02", 1),
                b"a\n",
            ):
                with self.assertRaises(ValueError):
                    prefix.project(io.BytesIO(bad), dest)

    def test_early(self):
        rows = list(p.early())
        self.assertEqual((rows[0][0][:7], rows[-1][0][:7]), ("1990-01", "1999-12"))
        self.assertEqual(len(rows[-37:]), 37)
        self.assertEqual((min(r[4] for r in rows[-37:]), max(r[4] for r in rows[-37:])), (496, 499))

    def test_key(self):
        row = {"signal_date": "2020-01-31", "security_id": "FIX"}
        self.assertIn(("2020-01-31", "FIX"), p.keyed([row]))
        for bad in ([row, row], [{**row, "security_id": ""}], [{**row, "signal_date": "2022-01-31"}]):
            with self.assertRaises(ValueError):
                p.keyed(bad)

    def test_presence(self):
        self.assertEqual(p.exists({"a": 0}, "a"), 1)
        for value in (None, float("nan"), float("inf")):
            self.assertEqual(p.exists({"a": 0, "b": value}, "a b"), 0)

    def test_feedback(self):
        row = dict(
            label_end_date="2010-04-30",
            available_at_utc=datetime(2010, 4, 30, 22, tzinfo=timezone.utc),
            status="observed_archive_proxy",
        )
        self.assertEqual(p.statuses(row)[2], "2010-04-30T22:00:00+00:00")
        self.assertEqual(p.statuses({**row, "status": "quarantine_issue_boundary"})[1:], ("", ""))
        with self.assertRaises(ValueError):
            p.statuses({**row, "available_at_utc": None})
        with self.assertRaises(ValueError):
            p.statuses({**row, "label_end_date": "2010-05-01"})

    def test_disjoint(self):
        with (p.HERE / "shared/signals.csv").open() as src:
            r = csv.DictReader(src)
            self.assertEqual(r.fieldnames, "signal_date security_id price7 price2 bars2 cfo".split())
            keys = set()
            for row in r:
                keys.add((row["signal_date"], row["security_id"]))
            self.assertEqual(len(keys), 64386)
        with (p.HERE / "shared/feedback.csv").open() as src:
            self.assertEqual(set((r["signal_date"], r["security_id"]) for r in csv.DictReader(src)), keys)
        for name in ("paths", "events"):
            with (p.HERE / f"shared/{name}.csv").open() as src:
                self.assertTrue(
                    all((r["signal_date"], r["security_id"]) in keys for r in csv.DictReader(src))
                )
