"""Контроли горизонтов, пропусков, источника и доступа по времени"""

from collections import Counter
from decimal import Decimal
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from archive import STAGES, Stop, classify, freeze, inputs, month, panel, past_counts, read
from archive import summarize_window, window
from horizons import analyze

DAY = "2000-01-31"
END = "2000-02-29"


def before(i, **changes):
    return dict(dict(series=f"ZZ{i}", spell=f"S{i}", signal=DAY, mom252_group="5",
                     conflict="0", history_adj="253", sources253="1"), **changes)


def after(i, **changes):
    return dict(dict(series=f"ZZ{i}", signal=DAY, month_end=END,
                     adj_end="1", member_end="1", same_source_end="1"), **changes)


class TimeTests(unittest.TestCase):
    def test_strict_day_and_future_mutation(self):
        def blocked():
            raise AssertionError("Чтение до завершения прошлого")
            yield

        snap = freeze(DAY, [before(1), before(2, mom252_group="1")])
        copy = dict(snap)
        self.assertIsNone(classify(DAY, snap, END, blocked(), cutoff=END))
        base = classify(DAY, snap, END, [after(1), after(2)], cutoff="2000-03-01")
        changed = classify(DAY, snap, END, [after(2, adj_end="0"), after(1)], cutoff="2000-03-01")
        assert base is not None and changed is not None
        self.assertEqual(base["p_1"], changed["p_1"])
        self.assertEqual(base["basic_1"] - changed["basic_1"], 1)
        self.assertEqual(snap, copy)

    def test_join_missing_values_and_duplicates(self):
        snap = freeze(DAY, [before(2)])
        with self.assertRaises(Stop):
            freeze(DAY, [before(2), before(2, spell="new")])
        with self.assertRaises(Stop):
            freeze(DAY, [before(2, mom252_group="")])
        for rows in ([], [after(2), after(2)], [after(1)], [after(2, signal=END)],
                     [after(2, adj_end="")], [after(2, month_end="2000-02-28")]):
            with self.assertRaises(Stop):
                classify(DAY, snap, END, rows, cutoff="2000-03-31")

    def test_stages_and_group_before_outcome(self):
        snap = freeze(DAY, [before(1, conflict="1", mom252_group=""),
                            before(2, history_adj="252", mom252_group=""),
                            before(3, sources253="2"), before(4), before(5),
                            before(6), before(7, mom252_group="1")])
        rows = [after(1), after(2), after(3), after(4, same_source_end="0"),
                after(5, member_end="0"), after(6, adj_end="0", member_end="0"), after(7)]
        c = classify(DAY, snap, END, reversed(rows), cutoff="2000-03-01")
        assert c is not None
        self.assertEqual([c[k] for k in STAGES], [5, 4, 3, 2, 1])
        self.assertEqual(c["no_adj_and_exit"], 1)
        self.assertEqual((c["strict_1"], c["strict_5"]), (1, 0))

    def test_current_and_monthly_thresholds(self):
        h = {month(DAY, j): Counter(basic=16) for j in range(-61, -1)}
        cal = {key: {"signal": key + "-28"} for key in h}

        def flag(p):
            return summarize_window(dict(signal=DAY, p=p), h, "basic", cal)["ready"]

        self.assertEqual((flag(16), flag(15)), (1, 0))
        h[min(h)]["basic"] = 15
        self.assertEqual(flag(16), 0)
        unknown = dict(h, **{min(h): None})
        report = summarize_window(dict(signal=DAY, p=16), unknown, "basic", cal)
        self.assertEqual((report["ready"], report["examples"], report["status"]), ("", "", "UNKNOWN"))


class CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = HERE.parents[1]
        cls.calendar, cls.axis, cls.snapshots = inputs(cls.folder)
        cls.past = past_counts(cls.folder, cls.calendar, cls.axis, cls.snapshots)
        cls.months, cls.details = panel(cls.axis, cls.calendar, cls.past)
        cls.windows, cls.losses, cls.shifts = analyze(cls.axis, cls.details, cls.past)

    def test_all_600_prefixes_and_contract(self):
        self.assertEqual(len(self.months), 600)
        self.assertEqual(len(self.details), 2400)
        for row, left in zip(self.axis, self.months, strict=True):
            fields = ["signal", "return_month", "rows", "p", "h60"]
            self.assertEqual(list(left), fields + ["train60", "train60_strict"])
            self.assertEqual([row[k] for k in fields], [left[k] for k in fields])
            day = row["signal"]
            only_closed = {m: v for m, v in self.past.items() if v[0] < day}
            w = window(day, self.past)
            self.assertEqual(w, window(day, only_closed))
            self.assertEqual((min(w), max(w), len(w)), (month(day, -61), month(day, -2), 60))
            altered = dict(only_closed)
            for i in (-1, 0, 1):
                altered[month(day, i)] = ("1900-01-01", Counter(basic=99999))
            self.assertEqual(w, window(day, altered))
        self.assertEqual(Counter(r["train60"] for r in self.months), {"": 38, 1: 562})
        self.assertEqual(Counter(r["train60_strict"] for r in self.months), {"": 38, 1: 502, 0: 60})

    def test_archival_width_by_direct_key_sets(self):
        # Прямые пересечения без накопительного счетчика в classify
        months = ("1970-01", "1994-12", "1995-12", "2021-09")
        by_month = {m: {} for m in months}
        for row in read(self.folder / "reference/after.csv.gz"):
            m = row["signal"][:7]
            if m in by_month:
                by_month[m][row["series"]] = row
        for m, rows in by_month.items():
            snap = self.snapshots[m]
            p = {k for k in snap if snap[k] is not None}
            basic = {k for k in p if rows[k]["adj_end"] == "1"}
            member = {k for k in basic if rows[k]["member_end"] == "1"}
            same = {k for k in member if rows[k]["same_source_end"] == "1"}
            strict = {k for k in same if snap[k] and snap[k][1]}
            for stage, keys in zip(STAGES, (p, basic, member, same, strict), strict=True):
                counts = self.past[m][1]
                self.assertEqual(counts[stage], len(keys))
                for g in ("1", "5"):
                    self.assertEqual(counts[stage + "_" + g],
                                     sum(1 for k in keys if snap[k] and snap[k][0] == g))

    def test_sole_bottleneck_and_recovery(self):
        weak = [m for m, (_, c) in self.past.items() if c["strict"] < 16]
        self.assertEqual(weak, ["1995-12"])
        self.assertEqual([self.past[weak[0]][1][k] for k in STAGES], [492, 491, 490, 469, 13])
        failures = [r for r in self.details if r["status"] == "PAST_LT16"]
        self.assertEqual((failures[0]["signal"], failures[-1]["signal"]), ("1996-02-29", "2001-01-31"))
        self.assertTrue(all(r["ge16"] == 59 and r["narrowest"] == "1995-12-29" for r in failures))
        self.assertEqual(self.months[-300]["train60_strict"], 0)
        self.assertEqual(self.months[-250]["train60_strict"], 1)

    def test_masks_and_return_years(self):
        self.assertEqual(len(self.windows), 32)
        for r in self.windows:
            self.assertEqual(r["outside"] + r["unknown"] + r["thin"] + r["ready"], r["required"])
            if r["scope"] == "full_mask" and r["years"] >= 35:
                self.assertEqual(r["eligible"], 311)
                self.assertEqual(r["full_years"], 20 if r["stage"] == "strict" else 25)
        strict = [r for r in self.windows if r["scope"] == "all" and r["stage"] == "strict"]
        self.assertEqual([r["longest"] for r in strict], [250, 250, 250, 252])
        self.assertEqual([r["full_years"] for r in strict], [20, 29, 34, 40])

    def test_distinct_origins_and_repeated_uses(self):
        self.assertEqual((len(self.losses), len(self.shifts)), (16, 80))
        for r in self.losses:
            self.assertEqual(r["removed"], r["no_adj"] + r["exit"] + r["end_source"] + r["history_source"])
            if r["weighting"] == "window":
                last = {row["signal"] for row in self.axis[-12*r["years"]:]
                        if r["scope"] == "all" or row["full_mask"] == "1"}
                for k in STAGES[1:]:
                    total = sum(d["examples"] for d in self.details if d["signal"] in last
                                and d["stage"] == k and d["known"] == 60)
                    self.assertEqual(r[k], total)
        first = self.losses[0]
        self.assertEqual((first["origins"], first["basic"], first["strict"]), (359, 178249, 152626))
        sample = {r["stage"]: r for r in self.shifts if r["years"] == 25
                  and r["scope"] == "all" and r["weighting"] == "origin"}
        for k in ("monthly_gap_pp", "loss5_minus_loss1_pp"):
            self.assertGreater(Decimal(sample["basic"][k]), 0)
            self.assertLess(Decimal(sample["strict"][k]), 0)
