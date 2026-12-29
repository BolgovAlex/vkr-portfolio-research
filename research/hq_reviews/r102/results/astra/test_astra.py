"""Авторские проверки изоляции, порога и знаменателей R102"""

from collections import Counter
from decimal import Decimal
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from gaps import FEATURES, LEVELS, compare, contrasts, eligibility, groups
from history import History, Key, Stop, Window, completed, join_after, shift, snapshot
from panel import decisions, horizons, key_rows, load


def current(i, day="2000-01-31"):
    return dict(signal=day, series=f"ZZ{i}", spell=f"S{i}", history_adj="253",
                conflict="0", mom21_group="1", mom252_group="5", vol63_group="3")


def outcome(i, **updates):
    return dict(dict(signal="2000-01-31", series=f"ZZ{i}", next_session="2000-02-01",
                     month_end="2000-02-29", close_next="1", close_end="1", adj_end="1",
                     member_end="1", same_source_end="1"), **updates)


def forbidden():
    raise AssertionError("Слишком раннее обращение к будущему")
    yield


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.snap = snapshot("2000-01-31", [current(i) for i in range(5)])
        self.post = [outcome(0), outcome(1, member_end="0"), outcome(2, same_source_end="0"),
                     outcome(3, adj_end="0"), outcome(4, close_next="0")]

    def test_incomplete_history_conflict_and_empty_group(self):
        s = snapshot("2000-01-31", [dict(current(1), conflict="1", mom21_group="",
                                            mom252_group="", vol63_group=""),
                                    dict(current(2), history_adj="252", mom252_group="")])
        self.assertFalse(s.p)
        self.assertEqual(s.groups["ZZ1"], ("EMPTY",) * 3)
        self.assertEqual(s.groups["ZZ2"], ("1", "EMPTY", "3"))
        self.assertEqual(snapshot("2000-01-31", []).p, ())

    def test_bad_key_or_outcome_is_not_zero(self):
        with self.assertRaises(Stop):
            snapshot("2000-01-31", [current(1), dict(current(1), spell="another")])
        for bad in [outcome(1), outcome(0, signal="1999-12-31"), outcome(0, adj_end=""),
                    outcome(0, close_end="0"), outcome(0, month_end="2000-02-28")]:
            with self.assertRaises(Stop):
                join_after(self.snap, "2000-02-29", [bad] + self.post[1:])
        with self.assertRaises(Stop):
            join_after(self.snap, "2000-02-29", self.post[1:])

    def test_after_strictly_later_and_nested(self):
        for day in ("2000-02-28", "2000-02-29"):
            self.assertIsNone(completed(self.snap, "2000-02-29", forbidden(), cutoff=day))
        block = completed(self.snap, "2000-02-29", reversed(self.post), cutoff="2000-03-01")
        assert block is not None
        self.assertEqual([k.series for k in block.basic], ["ZZ0", "ZZ1", "ZZ2", "ZZ4"])
        self.assertEqual([k.series for k in block.retained], ["ZZ0", "ZZ2", "ZZ4"])
        self.assertEqual([k.series for k in block.strict], ["ZZ0", "ZZ4"])
        h = History({"2000-01": self.snap}, {"2000-02": block.end}, {"2000-01": self.post})
        self.assertEqual(h.examples("2000-01", cutoff="2000-03-01"), block)
        self.assertIsNone(h.examples("2000-01", cutoff=block.end))

    def test_window_threshold_and_changed_spell(self):
        ids = tuple(Key("2000-01-31", str(i), str(i)) for i in range(16))
        past: dict[str, tuple[Key, ...] | None] = {
            shift("2005-02", j): ids for j in range(-61, -1)
        }
        self.assertTrue(Window(ids, past).ready)
        self.assertFalse(Window(ids[:-1], past).ready)
        past["2000-01"] = (*ids[:-1], ids[-1]._replace(spell="new"))
        self.assertTrue(Window(ids, past).ready)
        self.assertEqual(Window(ids, past).common(), 15)
        past["2000-01"] = ids[:-1]
        self.assertFalse(Window(ids, past).ready)
        past["2000-01"] = None
        self.assertIsNone(Window(ids, past).common())

    def test_membership_overlap_and_empty_bucket(self):
        after = join_after(self.snap, "2000-02-29",
                           self.post[:1] + [outcome(1, close_end="0", adj_end="0",
                                                    member_end="0")] + self.post[2:])
        rows = list(groups(self.snap, after))
        self.assertEqual(len(rows), 18)
        high = next(r for r in rows if r["feature"] == "mom252" and r["group"] == "5")
        self.assertEqual((high["size"], high["missing_next"], high["missing_end"],
                          high["left"], high["left_missing_next"], high["left_missing_end"]),
                         (5, 1, 1, 1, 0, 1))
        self.assertEqual(list(eligibility(self.snap, after))[4]["missing_strict"], 3)
        self.assertEqual(contrasts([rows[6]], [high], "next", "monthly")["status"], "UNKNOWN")


class BoundsTests(unittest.TestCase):
    @staticmethod
    def cell(m, group, n, missing):
        return dict(month=m, feature="mom21", group=group, size=n, missing_end=missing,
                    left=0, left_missing_end=0)

    def test_common_months_and_binary_extrema(self):
        # Во втором месяце нулевой знаменатель, его строки не входят и в объединение
        low = [self.cell(str(i), "1", n, m) for i, (n, m) in enumerate([(2, 1), (0, 0), (6, 0)])]
        high = [self.cell(str(i), "5", n, m) for i, (n, m) in enumerate([(5, 1), (8, 8), (2, 1)])]
        for mode in ("monthly", "pooled"):
            result = contrasts(low, high, "end", mode)
            self.assertEqual((result["months"], result["n1"], result["n5"]), (2, 8, 7))
            all_values = []
            for x, y, z in product((0, 1), repeat=3):
                if mode == "monthly":
                    value = (Fraction(y, 5) + Fraction(z, 2) - Fraction(x, 2)) / 2
                else:
                    value = Fraction(y + z, 7) - Fraction(x, 8)
                all_values.append(100 * value)
            for column, exact in [("lower_pp", min(all_values)), ("upper_pp", max(all_values)),
                                  ("gap_pp", all_values[-1])]:
                self.assertAlmostEqual(float(result[column]), float(exact), places=8)


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.axis, cls.archive = load(HERE.parents[4])
        cls.panel, cls.detail = decisions(cls.axis, cls.archive)

    def test_starts_and_minimum(self):
        self.assertEqual(len(self.panel), 300)
        for col in ("train60", "train60_strict", "h60", "h60_strict"):
            self.assertEqual([r[col] for r in self.panel], [0] * 50 + [1] * 250)
        for col in ("train60_cut2000", "strict_cut2000"):
            self.assertEqual([r[col] for r in self.panel], [0] * 98 + [1] * 202)
        self.assertEqual(self.panel[50]["month"], "2001-02")
        self.assertEqual(min(r["h60_strict_count"] for r in self.panel[50:]), 32)
        self.assertEqual(self.detail[0]["unknown"], 50)
        self.assertEqual(self.detail[200]["available_keys"], 14130)
        self.assertEqual(self.detail[201]["available_keys"], 13418)

    def test_longer_axes(self):
        rows = list(horizons(self.axis, self.archive, self.panel))
        self.assertEqual([r["no_slice"] for r in rows], [0, 109, 169, 289])
        self.assertEqual([r["missing_ready"] for r in rows], [50, 170, 230, 350])

    def test_every_cutoff_without_future(self):
        # Копия без будущих срезов и без исходов t-1 и t. Нельзя обращаться к ним даже из кеша
        archive = self.archive
        prefix = History({}, {}, {})
        for m in sorted(archive.outcomes):
            prefix.snapshots[m] = archive.snapshots[m]
            prefix.ends[m] = archive.ends[m]
            origin = shift(m, -2)
            if origin in archive.outcomes:
                prefix.outcomes[origin] = archive.outcomes[origin]
            if m < "1996-12":
                continue
            signal = prefix.ends[m]
            for mode in ("basic", "strict"):
                now = prefix.window(signal, mode)
                self.assertEqual(now, archive.window(signal, mode))
                self.assertEqual(len(now.past), 60)
                self.assertEqual((min(now.past), max(now.past)), (shift(m, -61), origin))
                self.assertTrue(all(prefix.ends[shift(d, 1)] < signal
                                    for d, ks in now.past.items() if ks is not None))

    def test_changed_future_and_wrong_date(self):
        full = self.archive
        m, t = "2001-02", full.ends["2001-02"]
        outcomes: dict = dict(full.outcomes)
        altered = History(dict(full.snapshots), full.ends, outcomes)
        altered.snapshots["2001-03"] = snapshot(full.ends["2001-03"], [])
        altered.outcomes["2001-01"] = forbidden()
        altered.outcomes[m] = [dict(r, member_end="0", same_source_end="0", adj_end="0")
                               for r in full.outcomes[m]]
        for mode in ("basic", "strict"):
            self.assertEqual(full.window(t, mode), altered.window(t, mode))
        end = full.ends["2001-03"]
        before = list(groups(full.snapshots[m], join_after(full.snapshots[m], end, full.outcomes[m])))
        after = list(groups(altered.snapshots[m], join_after(altered.snapshots[m], end,
                                                            altered.outcomes[m])))
        self.assertNotEqual(before, after)
        fields = ("feature", "group", "size")
        self.assertEqual([[r[k] for k in fields] for r in before],
                         [[r[k] for k in fields] for r in after])
        with self.assertRaises(Stop):
            altered.window("2001-02-27")

    def test_filter_reversal_on_fixed_groups(self):
        arc, rows = self.archive, []
        for m in sorted(arc.outcomes):
            if m < "1996-12":
                continue
            snap, end = arc.snapshots[m], arc.ends[shift(m, 1)]
            after = join_after(snap, end, arc.outcomes[m])
            strata = list(eligibility(snap, after))
            self.assertEqual(sum(int(r["size"]) for r in strata), len(snap.p))
            rows.extend(strata)
        stages = ("basic", "retained", "strict")
        data = [r for r in compare(rows, ("mom252",), stages)
                if r["period"] == "1997-2021" and r["weighting"] == "monthly"]
        self.assertEqual([(r["missing1"], r["missing5"]) for r in data],
                         [(3, 8), (103, 19), (249, 152)])
        self.assertEqual([Decimal(r["gap_pp"]) > 0 for r in data], [True, False, False])
        self.assertTrue(all(r["n1"] == r["n5"] == 21386 for r in data))

    def test_published_key_join_and_all_denominators(self):
        arc, totals, all_groups = self.archive, Counter(), []
        for m in sorted(arc.outcomes):
            snap, end = arc.snapshots[m], arc.ends[shift(m, 1)]
            after = join_after(snap, end, arc.outcomes[m])
            keys = list(key_rows(snap, end, after))
            if m <= "2021-09":
                block = arc.examples(m, cutoff=arc.ends[shift(m, 2)])
                assert block is not None
                for strict in (False, True):
                    check = tuple(Key(str(r["signal"]), str(r["series"]), str(r["spell"])) for r in keys
                                  if not strict or r["strict"])
                    self.assertEqual(check, block.strict if strict else block.basic)
            if m < "1996-12":
                continue
            totals.update(rows=len(after), p=len(snap.p), pairs=len(keys),
                          strict=sum(k["strict"] for k in keys))
            data = list(groups(snap, after))
            for feature in FEATURES:
                rows = [r for r in data if r["feature"] == feature]
                self.assertEqual(tuple(r["group"] for r in rows), LEVELS)
                self.assertEqual(sum(int(r["size"]) for r in rows), len(after))
                for h in ("next", "end"):
                    self.assertEqual(sum(int(r["missing_" + h]) for r in rows),
                                     sum(not getattr(x, "close_" + h) for x in after.values()))
            all_groups.extend(data)
        self.assertEqual(totals, dict(rows=149328, p=106892, pairs=106873, strict=106040))
        result = list(compare(all_groups))
        self.assertEqual(len(result), 48)
        self.assertEqual(Counter(r["months"] for r in result), {300: 12, 48: 12, 108: 12, 144: 12})
        for r in result:
            self.assertLessEqual(Decimal(r["left_lower_pp"]), Decimal(r["left_actual_pp"]))
            self.assertLessEqual(Decimal(r["left_actual_pp"]), Decimal(r["left_upper_pp"]))
        annual = next(r for r in result if (r["period"], r["feature"], r["weighting"], r["horizon"])
                      == ("1997-2021", "mom252", "pooled", "end"))
        self.assertEqual((annual["missing1"], annual["missing5"]), (3, 8))
        self.assertAlmostEqual(float(annual["gap_pp"]), 500 / 21386, places=8)


if __name__ == "__main__":
    unittest.main()
