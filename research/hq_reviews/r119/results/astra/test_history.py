"""Авторские проверки на календаре Astra и изолированных примерах"""

import importlib.util
import unittest
from fractions import Fraction as F
from pathlib import Path


def load():
    spec = importlib.util.spec_from_file_location("astra_run", Path(__file__).with_name("run.py"))
    if not spec or not spec.loader:
        raise ImportError("run")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load()
api = run.api
ROOT = Path(__file__).resolve().parents[5]


def history() -> list[dict]:
    return [dict(month=f"{1972+i//12}-{i%12+1:02d}", p9="10", strict9="8", quoted9="9")
            for i in range(75)]


class SliceTests(unittest.TestCase):
    def test_calendar_edges(self):
        rows = history()
        self.assertIsNone(api.window(rows, "1977-10"))
        self.assertIsNone(api.window(rows[10:], "1977-11"))
        self.assertIsNone(api.window(rows[:68], "1977-11"))
        self.assertIsNone(api.window([], "1977-11"))
        rows[9]["p9"] = "14"
        rows[68]["strict9"] = "2"
        rows[8]["p9"] = "unknown outside slice"
        self.assertEqual(api.window(rows[9:69], "1977-11"),
                         {"total": 604, "missing_p": 130, "missing_q": 64})
        self.assertEqual(api.window(rows[:69], "1977-11"), api.window(rows[9:69], "1977-11"))

    def test_future_not_read(self):
        rows = history()
        expected = api.window(rows[:69], "1977-11")
        for r in rows[69:]:
            del r["p9"], r["strict9"], r["quoted9"]
        self.assertEqual(api.window(rows, "1977-11"), expected)

    def test_denominator_and_unknown(self):
        rows = history()
        rows[68].update(strict9=0, quoted9=0)
        self.assertEqual(api.window(rows, "1977-11"),
                         dict(total=600, missing_p=128, missing_q=69))
        rows[68]["quoted9"] = "UNKNOWN"
        self.assertIsNone(api.window(rows, "1977-11"))
        rows[68]["quoted9"] = "11"
        with self.assertRaises(ValueError):
            api.window(rows, "1977-11")

    def test_bad_month_or_count(self):
        rows = history()
        for value in ("2021-13", "2021-1", "2021/01", "1977-00", None):
            with self.assertRaises(ValueError):
                api.window(rows, value)
        for value in (True, -1, "1.5", "-1", "1e2"):
            with self.assertRaises(ValueError):
                api.window([*rows[:68], dict(rows[68], strict9=value)], "1977-11")

    def test_holes_and_duplicates(self):
        rows = history()
        for bad in (rows[:48]+rows[49:], rows[:49]+rows[48:], rows[:69]+[rows[68]],
                    rows[:4]+rows[5:], rows[::-1]):
            with self.assertRaises(ValueError):
                api.window(bad, "1977-11")

    def test_no_missing(self):
        rows = [dict(r, strict9="10", quoted9="10") for r in history()]
        self.assertEqual(api.window(rows, "1977-11"), dict(total=600, missing_p=0, missing_q=0))
        self.assertEqual(api.threshold(600, 0), 0)
        self.assertEqual(api.interval(600, 0, F(1, 3)), (F(1, 3), F(1, 3)))


class BoundTests(unittest.TestCase):
    def test_touch_and_reversal(self):
        self.assertEqual(api.threshold(5, 1), F(1, 4))
        for x in (F(1, 8), F(1, 4), F(3, 8)):
            lo, hi = api.interval(5, 1, x)
            self.assertEqual((lo, hi), ((4*x-1)/5, (4*x+1)/5))
            self.assertEqual(api.interval(5, 1, -x), (-hi, -lo))
            self.assertEqual(lo > 0, x > F(1, 4))
            self.assertEqual(lo < 0, x < F(1, 4))

    def test_shared_missing_outcome(self):
        # Одна пропущенная пара входит и в первое, и во второе окно
        a = api.interval(3, 1, F(1, 2))
        b = api.interval(5, 1, F(1, 4))
        pooled = api.interval(8, 2, F(1, 3))
        for i, y in enumerate((-1, 1)):
            self.assertEqual((3*a[i]+5*b[i])/8, F(2+2*y, 8))
            self.assertEqual(pooled[i], F(2+2*y, 8))

    def test_no_guarantee(self):
        self.assertIsNone(api.interval(0, 0, None))
        self.assertIsNone(api.threshold(10, 10))
        self.assertEqual(api.interval(10, 10, None), (-1, 1))
        self.assertEqual(api.interval(10, 5, 1), (0, 1))
        with self.assertRaises(ValueError):
            api.interval(10, 5, F(11, 10))
        with self.assertRaises(ValueError):
            api.threshold(1, 2)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.months, cls.gaps = run.read_inputs(ROOT)
        cls.history = run.reconcile(cls.months, cls.gaps)
        cls.windows = run.build_windows(cls.months, cls.history)
        cls.plans = run.analyze(cls.windows, cls.history)[0]

    def test_every_truncated_window(self):
        self.assertEqual(len(self.windows), 530)
        for t, w in enumerate(self.windows, 70):
            source = self.months[t-61:t-1]
            n = sum(int(r["p9"]) for r in source)
            self.assertEqual(w["total"], n)
            self.assertEqual(w["missing_p"], n - sum(int(r["strict9"]) for r in source))
            self.assertEqual(w["missing_q"], n - sum(int(r["quoted9"]) for r in source))
            self.assertLess(w["last_end"], w["signal"])
            self.assertEqual(w["recovered"] + w["other_q"] + w["absent"], w["missing_p"])
            self.assertEqual(api.window(self.months, w["month"]), api.window(source, w["month"]))
        self.assertEqual(self.windows[-1]["last_s"], "2021-10")

    def test_gap_counts(self):
        gaps = [r for r in self.gaps if r["band"] != "short"
                and "1991-12" <= r["month"] <= "2021-10"]

        def by(k, v):
            return sum(int(r["n"]) for r in gaps if r[k] == v)

        d = self.plans["25"]["distinct"]
        self.assertEqual(d["absent"], by("end_ret", "absent"))
        self.assertGreater(by("end_price", "blank"), 0)
        self.assertEqual(d["recovered"], by("q", "1"))
        self.assertEqual(d, dict(total=1109947, missing_p=12739, missing_q=6983,
                                 recovered=5756, absent=6134, recovered_positive=5371))

    def test_missing_cell_is_not_zero_without_reconciliation(self):
        for gaps in (self.gaps[1:], self.gaps+self.gaps[:1],
                     [dict(self.gaps[0], q="1")]+self.gaps[1:]):
            with self.assertRaises(ValueError):
                run.reconcile(self.months, gaps)

    def test_repeated_vs_equal_dates(self):
        for plan, dates in zip(self.plans.values(), (300, 420, 480, 530)):
            self.assertEqual(plan["dates"], dates)
            for k in ("p", "q"):
                samples = self.windows[-dates:]
                rates = [F(r["missing_"+k], r["total"]) for r in samples]
                self.assertEqual(plan[k]["equal_date_rate"], format(sum(rates)/dates, ".12f"))
                self.assertNotEqual(sum(rates)/dates, plan[k]["pooled"])
                self.assertEqual(plan[k]["complete"], 0)
                self.assertEqual(plan[k]["median"], sorted(rates)[dates//2-1])
                self.assertEqual(plan[k]["peak_rate"], max(rates))
        p, q = self.plans["25"]["p"], self.plans["25"]["q"]
        self.assertEqual((p["threshold"], q["threshold"]), (F(677168, 56593829), F(380134, 56890863)))
        self.assertEqual(api.interval(57270997, 380134, q["threshold"])[0], 0)

    def test_intervals_and_ties(self):
        self.assertEqual(self.plans["25"]["p"]["peak_12"], "2001-07/2002-06")
        self.assertEqual(self.plans["25"]["q"]["peak_12"], "2002-01/2002-12")
        s = [dict(month=i, missing_q=i, total=3*i) for i in (1, 2, 3)]
        self.assertEqual(len(run.worst(s, 2, "q")), 2)
        for block in run.annual_peaks(self.windows):
            self.assertEqual(block["start"][:4], block["end"][:4])
            self.assertEqual(api.index(block["end"])-api.index(block["start"])+1, block["signals"])

    def test_illustration(self):
        plan = self.plans["25"]
        ex = run.example(self.windows, plan)
        self.assertLess(ex["p"]["lower"], 0)
        self.assertGreater(ex["q"]["lower"], 0)
        self.assertEqual((ex["p"]["inconclusive"], ex["q"]["inconclusive"]), (174, 8))
        self.assertEqual(ex["q"]["runs"], [dict(start="2002-03", end="2002-10", dates=8)])
        self.assertEqual(F(56593829, 100)+297034*ex["required_extra_mean"], 380134)
