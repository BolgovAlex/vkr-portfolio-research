import io
import sys
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r181 import feed
from r181.results.astra import api, run


class TestCalendar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = feed.cases()
        with patch.object(feed, "cases", return_value=cls.rows):
            cls.report = api.study()

    def test_only_signal(self):
        with patch.object(feed, "cases", side_effect=AssertionError):
            for s in feed.signals():
                fields = {k: s[k] for k in ("size", "common", "good")}
                record = api.admission(fields.copy())
                self.assertEqual(record, api.admission(s))
                self.assertEqual((record["ready"], record["reason"]), (s["ready"], s["reason"]))
                self.assertEqual(record["basket_ok"], not (s["small"] or s["short"]))
                self.assertEqual(record["training_ok"], not s["training"])

    def test_boundary_and_double_refusal(self):
        for size, common, good, reason in (
            (8, 36, 36, "READY"), (7, 36, 36, "J16_ONLY"),
            (8, 35, 36, "J16_ONLY"), (8, 36, 35, "B_ONLY"),
            (0, 0, 35, "BOTH"), (7, 35, 35, "BOTH"),
        ):
            s = dict(size=size, common=common, good=good)
            self.assertEqual(api.admission(s)["reason"], reason)
        s = next(r["signal"] for r in self.rows if r["day"] == "2002-04-30")
        self.assertEqual(api.admission(s), dict(ready=False, basket_ok=False,
                                                training_ok=False, reason="BOTH"))
        with self.assertRaises(ValueError):
            api._verified(dict(s, ready=True))
        with self.assertRaises(ValueError):
            api.admission(dict(s, good=None))
        flags = self.report["basket_flags"]
        self.assertEqual(flags["empty"], dict(count=51, also_training_failed=24))
        self.assertEqual(flags["nonempty_small"], dict(count=12, also_training_failed=10))
        self.assertEqual(flags["nonempty_short"]["count"], 0)

    def test_cash_pause(self):
        cash = self.report["cash"]
        self.assertEqual((cash["count"], cash["longest"], cash["years"]),
                         (65, 63, [2001, 2002, 2003, 2004]))
        self.assertEqual((cash["start"], cash["finish"]), ("2000-01-31", "2005-04-29"))
        pause = [r for r in self.rows if r["day"] >= cash["start"] and r["end"] <= cash["finish"]]
        self.assertEqual(Counter(r["signal"]["reason"] for r in pause),
                         {"J16_ONLY": 27, "BOTH": 34, "B_ONLY": 2})
        self.assertEqual(self.report["by_year"]["2006"]["J16_ONLY"], 1)
        self.assertEqual(self.report["by_year"]["2005"]["READY"], 7)
        self.assertTrue(all(sum(v.values()) == 12 for v in self.report["by_year"].values()))

    def test_removing_one_barrier(self):
        coverage = self.report["coverage"]
        expected = {
            "observed": (235, 18, 206, 52, 31),
            "without_basket": (264, 21, 242, 25, 22),
            "without_training": (237, 18, 206, 50, 33),
            "without_min_size": (237, 19, 215, 52, 22),
            "without_common": (235, 18, 206, 52, 31),
            "without_both": (300, 25, 289, 0, 0),
        }
        for name, target in expected.items():
            r = coverage[name]
            w = r["windows12"]
            self.assertEqual((r["count"], len(r["years"]), w["all"], w["none"], w["mixed"]),
                             target)
            self.assertEqual(w["all"] + w["none"] + w["mixed"], w["total"])
        restored = set(coverage["without_min_size"]["years"]) - set(coverage["observed"]["years"])
        self.assertEqual(restored, {2006})

    def test_rolling_windows(self):
        # Независимый подсчет однородных окон по длинам непрерывных серий
        windows = Counter()
        for ready, span in groupby(self.rows, key=lambda x: x["signal"]["ready"]):
            windows[ready] += max(0, len(list(span)) - 11)
        w = self.report["coverage"]["observed"]["windows12"]
        self.assertEqual((w["all"], w["none"], w["total"]), (windows[True], windows[False], 289))
        losses = self.report["losses"]["windows12"]
        self.assertEqual((losses["BOTH"], losses["same_month"], losses["separate_only"]),
                         (47, 45, 2))
        separate = []
        for i in range(289):
            labels = {r["signal"]["reason"] for r in self.rows[i:i + 12]}
            if {"J16_ONLY", "B_ONLY"} <= labels and "BOTH" not in labels:
                separate.append(self.rows[i]["day"])
        self.assertEqual(separate, ["2005-02-28", "2005-03-31"])

    def test_scope_and_strict_boundary(self):
        phases = self.report["phases"]
        self.assertEqual(phases["all"]["signals"], 300)
        self.assertEqual(phases["nominal"]["signals"], 137)
        for group in feed.GROUPS:
            a = phases["all"]["groups"][group]
            n = phases["nominal"]["groups"][group]
            self.assertEqual((a["ready_strict_in"]["count"], a["ready_strict_out"]["count"]),
                             (206, 205))
            self.assertEqual((n["strict_in"], n["strict_out"]), (108, 107))
            self.assertEqual(n["lost_strict_signals"], ["2019-06-28"])
            self.assertEqual(a["ready_strict_out"]["finish"], "2019-06-28")
        self.assertEqual(sum(137 - b["strict_in"] for b in phases["nominal"]["books"].values()),
                         116)

    def test_cli_stop(self):
        with TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], tmp]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(Path(tmp).iterdir()))
