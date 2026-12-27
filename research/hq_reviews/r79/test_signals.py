"""Искусственные примеры без чтения архива или вызова моделей"""
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import read_signals as link


def sample():
    ids = ["CUSIP.%09d" % i for i in range(16)]
    replacement = ids[:-1] + ["CUSIP.000000099"]
    day = date(2015, 1, 1)
    dates = [[(day + timedelta(days=30*i+k)).isoformat() for k in (0, 1, 31)] for i in range(60)]
    base = dict(ids=ids, matched=59)
    selected = dict(ids=replacement, matched=60, complete_intervals=dates,
                    ranks=[[(i + 0.5) / 60] * 16 for i in range(60)])
    forecast = dict(ids=replacement[:], training_rows=100, last_train_exit=dates[-1][2],
                    training_dates=[dates[0][0], dates[-1][0]],
                    forecasts={m: [[-0.1, 0, 0.1] for _ in ids] for m in link.METHODS})
    item = dict(year="2021", signal="2021-01-29")
    sources = {"coverage": {"basket": {"ids": ids[::-1]}}, "ranks": base,
               "rank_addition": selected, "forecast": forecast}
    return {("2021", k): {item["signal"]: v} for k, v in sources.items()}, item


class Tests(unittest.TestCase):
    def setUp(self):
        self.data, self.item = sample()
        self.stamp = self.item["signal"]
        self.row = self.data["2021", "rank_addition"][self.stamp]
        self.f = self.data["2021", "forecast"][self.stamp]

    def match(self):
        return link.match(self.data, self.stamp, self.item)

    def test_correct(self):
        status, out = self.match()
        self.assertEqual((status["changed"], status["basket_order"], status["published"]),
                         (1, 0, "UNKNOWN"))
        self.assertEqual(out["ranks"][-1], [60] * 16)
        self.assertEqual((status["base_matched"], status["selected_complete_intervals"]), (59, 60))
        for k in ("published", "valuation_inputs", "original_training", "trading_calendar", "events"):
            self.assertEqual(status[k], "UNKNOWN")

    def test_ordinary(self):
        for key in ("forecast", "ranks"):
            self.data["2020", key] = {"2020-03-31": self.f if key == "forecast" else self.row}
        status, out = link.match(self.data, self.stamp, dict(year="2020", signal="2020-03-31"))
        self.assertEqual((status["basket_set"], out["replaced"]), ("UNKNOWN", False))

    def test_bad(self):
        for reason, fn in [
            ("Q_ORDER", lambda: self.f["forecasts"]["history"][0].reverse()),
            ("Q_TYPE", lambda: self.f["forecasts"]["history"][0].__setitem__(1, False)),
            ("RANK_GRID", lambda: self.row["ranks"][0].__setitem__(2, 1 / 60)),
            ("RANK_GRID", lambda: self.row["ranks"].__setitem__(1, self.row["ranks"][0])),
            ("IDS", lambda: self.f["ids"].__setitem__(0, "PRIVATE")),
            ("FORECAST_ORDER", lambda: self.f["ids"].reverse()),
            ("CUTOFF", lambda: self.row["complete_intervals"][-1].__setitem__(2, self.stamp)),
            ("TRAINING", lambda: self.f.update(last_train_exit="2019-01-01")),
            ("CHAIN", lambda: self.row["complete_intervals"].reverse()),
            ("REPLACEMENT", lambda: self.data["2021", "ranks"][self.stamp].update(matched=60)),
            ("MISSING", lambda: self.data["2021", "rank_addition"].clear()),
            ("BASKET", lambda: self.data["2021", "coverage"][self.stamp]["basket"]["ids"].__setitem__(0, "CUSIP.000000555")),
        ]:
            with self.subTest(reason=reason):
                self.setUp()
                fn()
                status, result = self.match()
                self.assertIsNone(result)
                self.assertEqual(status["reason"], reason)
                if reason in ("TRAINING", "CUTOFF", "CHAIN"):
                    self.assertEqual(status["selected_complete_intervals"], "UNKNOWN")

    def test_parser(self):
        for raw in (b'{"x":3,"x":1}', b'[NaN]', b'1e400', b'{}{}', b'Infinity', b'-Infinity'):
            with self.assertRaises((link.Gap, ValueError)):
                link.parse(raw)

    def test_scope(self):
        code = b'REPLACED = "2021-01-29"'
        self.assertEqual(link.replacement(code, {self.stamp}), self.stamp)
        for bad in (code + b"\n" + code, b'REPLACED = "2030-01-01"', b'REPLACED = call()'):
            with self.assertRaises(link.Gap):
                link.replacement(bad, {self.stamp})

    def test_missing_grant(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name) / "missing"
            with patch.object(link, "git", return_value=b'{"reviewed":"bad"}'), \
                 patch.object(link, "load_sources") as loader, self.assertRaises(link.Gap):
                link.build(dest)
            loader.assert_not_called()
            self.assertFalse(dest.exists())

    def test_separation(self):
        self.f["outcome"] = "SECRETVALUE"
        future = dict(year="2021", signal="2021-03-31")
        self.data["2021", "forecast"][future["signal"]] = deepcopy(self.f)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            link.write(folder, [self.item, future], self.data, self.stamp)
            result = (folder / "compatible.json").read_bytes()
            self.assertNotIn(b"SECRETVALUE", result)
            self.assertNotIn(future["signal"].encode(), result)
            self.assertIn(b"UNKNOWN,MISSING", (folder / "link.csv").read_bytes())


if __name__ == "__main__":
    unittest.main()
