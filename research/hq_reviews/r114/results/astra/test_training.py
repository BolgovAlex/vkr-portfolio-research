"""Проверки на закрепленных численностях, подмены только для отсутствующих ветвей"""

from collections import Counter
import importlib.util
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
api = run.load("api")


class CalendarOnly(dict):
    """За пределами окна чтение любого счетчика немедленно прерывает тест"""

    def __getitem__(self, key):
        if key != "month":
            raise AssertionError("forbidden field")
        return super().__getitem__(key)

    def get(self, key, default=None):
        return self[key]


class TrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        run.verify(ROOT)
        cls.rows = list(run.read(ROOT/run.REVIEW/"shared/labels.csv"))
        cls.window = [r for r in cls.rows if "1991-12" <= r["month"] <= "1996-11"]

    def test_exact_key_set_and_edges(self):
        ref = dict(status="OK", features=144878, labels=142706, left=14, minimum=1639)
        self.assertEqual(api.training("1997-01", iter(self.window), "p"), ref)
        self.assertEqual(api.training("1997-01", self.rows, "p"), ref)
        self.assertEqual(api.training("1997-01", self.rows, "q"),
                         dict(ref, labels=144285, minimum=1650, left=15))

    def test_no_access_outside_window(self):
        for mode in run.MODES:
            rows = [r if "1991-12" <= r["month"] <= "1996-11" else CalendarOnly(month=r["month"])
                    for r in self.rows]
            self.assertEqual(api.training("1997-01", rows, mode), api.training("1997-01", self.window, mode))
        safe = [{k: v for k, v in r.items() if k == "month" or k.startswith("q_")} for r in self.window]
        self.assertEqual(api.training("1997-01", safe, "q"), api.training("1997-01", self.rows, "q"))

    def test_missing_month_not_replaced(self):
        unknown = dict(status="UNKNOWN", features=None, labels=None, left=None, minimum=None)
        for omit in ("1991-12", "1993-07", "1996-11"):
            self.assertEqual(api.training("1997-01", [r for r in self.rows if r["month"] != omit], "p"),
                             unknown)
        self.assertEqual(api.training("1997-01", [r for r in self.rows if r["month"] >= "1992-01"], "p"),
                         unknown)
        self.assertEqual(api.training("1977-10", self.rows, "q"), unknown)
        self.assertEqual(api.training("1972-01", [], "p"), unknown)

    def test_partial_unknown(self):
        first, *rest = self.window
        result = api.training("1997-01", [dict(first, p_left="")]+rest, "p")
        self.assertEqual(result, dict(status="UNKNOWN", features=144878, labels=142706, left=None, minimum=1639))
        result = api.training("1997-01", [dict(first, p_label="")]+rest, "p")
        self.assertEqual(result, dict(status="UNKNOWN", features=144878, labels=None, left=14, minimum=None))

    def test_zero_is_known(self):
        first, *rest = self.window
        result = api.training("1997-01", [dict(first, p_features="0", p_label="0", p_left="0")]+rest, "p")
        self.assertEqual(result, dict(status="OK", features=144878-1654, labels=142706-1639, left=14, minimum=0))

    def test_invalid_calendar_and_rows(self):
        for month in (None, "1997-1", "1997-00", "1997-13", "1997/01", "0000-11", "1997-01-01"):
            with self.assertRaises(ValueError):
                api.training(month, self.window, "p")
        with self.assertRaises(ValueError):
            api.training("1997-01", self.window, "P")
        first, *rest = self.window
        for rows in (None, {}, "", [None], [{}], [{"month": "1991-12"}],
                     [first, first]+rest, [rest[0], first]+rest[1:]):
            with self.assertRaises(ValueError):
                api.training("1997-01", rows, "p")
        for edits in (dict(month="bad"), dict(p_label=1), dict(p_label="-1"), dict(p_label="1.5"),
                      dict(p_left="1640"), dict(p_features="1638"), dict(p_features="0", p_label="", p_left="1")):
            with self.assertRaises(ValueError):
                api.training("1997-01", [dict(first, **edits)]+rest, "p")


class CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.summary = run.analyze(ROOT)
        cls.source = list(run.read(ROOT/run.REVIEW/"shared/labels.csv"))
        cls.periods = {(v["mode"], v["period"]): v for v in cls.data["periods"]}

    def test_every_window_by_index(self):
        for mode in run.MODES:
            results = [v for v in self.data["windows"] if v["mode"] == mode]
            self.assertEqual(len(results), 600)
            for i, record in enumerate(results):
                self.assertEqual(record["month"], self.source[i]["month"])
                if i < 70:
                    self.assertEqual(record["status"], "UNKNOWN")
                    self.assertIsNone(record["labels"])
                    continue
                rows = self.source[i-61:i-1]
                self.assertEqual(len(rows), 60)
                self.assertEqual(record["status"], "OK")
                self.assertEqual((record["first_s"], record["last_s"]),
                                 (rows[0]["month"], rows[-1]["month"]))
                self.assertLess(rows[-1]["end"], record["signal"])
                for dest, key in (("features", "features"), ("labels", "label"), ("left", "left")):
                    counts = [int(row[mode+"_"+key]) for row in rows]
                    self.assertEqual(record[dest], sum(counts))
                    if dest == "labels":
                        self.assertEqual(record["minimum"], min(counts))
                self.assertEqual(record["labels"], record["left"]+record["if_drop_left"])

    def test_calendar_lengths(self):
        for mode in run.MODES:
            early = self.periods[mode,"years_50"]
            self.assertEqual((early["first9"], early["first"], early["first72"]),
                             ("1972-10", "1977-11", "1978-01"))
            self.assertEqual((early["available"], early["unknown"], early["complete_years"]), (530, 70, 44))
            self.assertEqual(early["months_training_before72"], 2)
            for name, n in (("main_300", 300), ("years_35", 420), ("years_40", 480)):
                rec = self.periods[mode, name]
                self.assertEqual(rec["available"], n)
                self.assertEqual(rec["today9"], rec["full_on9"])
                self.assertEqual(rec["lost_by_72"]+rec["today72"], rec["today9"])

    def test_unique_pairs_and_multiplicity(self):
        uses = Counter(v["month"] for t in range(300,600) for v in self.source[t-61:t-1])
        self.assertEqual((len(uses), sum(uses.values()), max(uses.values())), (359, 18000, 60))
        self.assertEqual((uses["1991-12"], uses["2021-10"], uses["2021-11"], uses["2021-12"]), (1, 1, 0, 0))
        for mode in run.MODES:
            record = self.periods[mode, "main_300"]
            for row in self.data["historical"]:
                if row["mode"] == mode:
                    self.assertEqual(row["uses_main_300"], uses[row["month"]])
            for output, field in (("features","features"), ("labels","label"), ("left","left")):
                key = mode+"_"+field
                pairs = {s["month"]: int(s[key]) for s in self.source if s["month"] in uses}
                self.assertEqual(record["unique_"+output], sum(pairs.values()))
                self.assertEqual(record["uses_"+output], sum(pairs[m]*c for m,c in uses.items()))
        p = self.periods["p", "main_300"]
        self.assertEqual((p["unique_labels"], p["unique_left"], p["uses_left"]), (1097208, 94, 4866))

    def test_december_adds_october_to_training(self):
        for mode in run.MODES:
            full = self.periods[mode, "main_300"]
            prior = self.periods[mode, "first_299"]
            new = self.periods[mode, "last_1"]
            self.assertEqual(full["unique_labels"]-prior["unique_labels"], int(self.source[-3][mode+"_label"]))
            self.assertEqual(full["uses_labels"]-prior["uses_labels"], new["uses_labels"])
            last = next(r for r in self.data["outcome_periods"] if r["period"] == "last_1" and r["mode"] == mode)
            self.assertEqual(last["labels"], int(self.source[-1][mode+"_label"]))
            self.assertEqual(last["features"], 3371)

    def test_truncation_and_poisoning(self):
        proof = self.summary["isolation"]
        self.assertEqual((proof["prefix_equal"], proof["poisoned_equal"]), (1200, 1200))
        self.assertEqual((proof["two_poisoned"], proof["one_poisoned"]), (1198, 2))
        for v in self.data["isolation"]:
            self.assertEqual(v["history_rows"], 3*(api.month_id(v["month"])-api.month_id("1972-01")+1))
            if v["prefix_end"]:
                self.assertEqual(api.month_id(v["month"])-api.month_id(v["prefix_end"]), 2)
