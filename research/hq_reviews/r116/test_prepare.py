import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pandas as pd


def load(name):
    spec = spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


prep = load("prepare")
rules = load("rules")


class Inputs(unittest.TestCase):
    def setUp(self):
        self.src = {"date": "2015-03-02", "issue": "1"}
        self.current = {**self.src, "signal": "2015-02-27", "old": "100", "quote": "OK"}
        self.older = {**self.current, "signal": "2015-01-30", "old": "100.01"}
        self.empty = {**self.current, "old": "", "quote": "BASIS"}

    def test_strict_key(self):
        for row in (
            self.current,
            dict(self.older, issue="2"),
            dict(self.older, signal=self.older["date"]),
        ):
            with self.assertRaises(ValueError):
                rules.decide([row, self.current], {})
        with self.assertRaises(ValueError):
            rules.decide([self.current], dict(self.src, date="2015-03-03"))

    def test_contradiction(self):
        rows = [self.current, self.older]
        self.assertEqual(rules.decide(rows, {})["main"], "")
        self.assertEqual(
            rules.decide(rows, dict(self.src, cta="100.003"))["main"], "100.003"
        )
        self.assertEqual(
            rules.decide(rows, dict(self.src, cta="100|101"))["cta_first"], ""
        )

    def test_sensitivity(self):
        v = rules.decide([self.current], dict(self.src, cta="100.003"))
        self.assertEqual((v["main"], v["cta_first"]), ("", "100.003"))

    def test_supplements(self):
        self.assertEqual(
            rules.decide([self.empty], dict(self.src, extra="55"))["main"], "55"
        )
        self.assertEqual(
            rules.decide([self.empty], dict(self.src, extra="55", anchor="56"))["main"],
            "",
        )
        self.assertEqual(rules.decide([self.empty], {})["reason"], "NO_MARK")
        self.assertEqual(rules.decide([self.empty, self.older], {})["main"], "100.01")
        self.assertEqual(self.empty["quote"], "BASIS")

    def test_no_zero(self):
        with self.assertRaises(ValueError):
            rules.decide([self.empty], dict(self.src, extra="0"))

    def test_utc(self):
        anchor = pd.DataFrame(
            {
                "nominal_mark_admitted": [True] * 3,
                "signal_at_utc": [pd.Timestamp("2010-10-29 20:00:00+00:00")] * 3,
                "latest_anchor_published_at_utc": [
                    pd.Timestamp("2010-10-29 20:00:00+00:00"),
                    pd.Timestamp("2010-10-29 22:00:00+00:00"),
                    pd.NaT,
                ],
            }
        )
        self.assertEqual(list(prep.anchors(anchor).index), [0])

    def test_freshness(self):
        quote = {
            "cta_consolidated_" + k: v
            for k, v in {
                "close_usd": "17.034",
                "close_raw": "17.0340",
                "source_line": "4",
                "volume": "3",
                "time": "19:59",
                "prev_close_date": "",
            }.items()
        }
        self.assertEqual(prep.fresh(quote), "17.034")
        for field, value in (
            ("volume", "0"),
            ("prev_close_date", "2012-01-03"),
            ("time", ""),
            ("source_line", "0"),
            ("close_raw", "17.03"),
        ):
            with self.assertRaises(ValueError):
                prep.fresh({**quote, "cta_consolidated_" + field: value})
