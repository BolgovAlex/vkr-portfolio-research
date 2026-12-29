import importlib.util
import inspect
import subprocess
import sys
import unittest
from dataclasses import replace
from datetime import date
from fractions import Fraction as F
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from analysis_r103 import analyze, longest_interval, streaks_for, supported_suffix
from archive import Archive, Calendar, Feature, Outcome, load, month_index, month_text, read_keyed
from lesson import EXAMPLE_CODES, EXAMPLE_OLD, NAV, staircase
from markowitz import target, target_at_risk
from pools import cut1996, pool_at


def day1(month):
    return date.fromisoformat(month_text(month) + "-01")


def synthetic(month=month_index("2001-02")):
    months = range(month-61, month-1)
    dates = {m: Calendar(day1(m), 1, None, True) for m in months}
    dates[month] = Calendar(day1(month), 1, None, True)
    features = {m: {"TEST": Feature("SPELL", 253, 1, False)} for m in (*months, month)}
    after = {m: {"TEST": Outcome(day1(m+1), True, True, True)} for m in months}
    return Archive(decisions=(), dates=dates, features=features, after=after, calendar_diffs=(), hashes={})


class MarkowitzTests(unittest.TestCase):
    def test_exact_importlib_interface_outside_role_directory(self):
        path = Path(__file__).with_name("markowitz.py")
        spec = importlib.util.spec_from_file_location("training_markowitz", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(list(inspect.signature(mod.target).parameters), ["nav", "old", "codes"])
        probe = (
            "import importlib.util,sys;"
            "s=importlib.util.spec_from_file_location('external_role',sys.argv[1]);"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
            "assert m.target(100000000000,(750,400),'NN') == (750,375)"
        )
        with TemporaryDirectory() as isolated:
            subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(path)], cwd=isolated, check=True)

    def test_all_nine_codes_and_positions_on_both_sides_of_the_caps(self):
        for old in ((0, 0), (749, 374), (750, 375), (751, 376), (1000, 500), (1600, 650)):
            a = dict(U=1000, D=0, N=min(old[0], 750))
            b = dict(U=500, D=0, N=min(old[1], 375))
            for x, y in product("UND", repeat=2):
                out = target(NAV, old, x+y)
                self.assertEqual(out, (a[x], b[y]))
                self.assertIs(type(out), tuple)
                self.assertTrue(all(type(s) is int for s in out))

    def test_missing_values_have_a_different_status_from_bad_types(self):
        for args in ((None, (0, 0), "NU"), (NAV, None, "UU"), (NAV, (0, None), "NN"), (NAV, (0, 0), None)):
            with self.assertRaisesRegex(ValueError, "^UNKNOWN"):
                target(*args)
        for args in ((True, (0, 0), "UU"), (0, (0, 0), "UD"), (NAV, [0, 0], "UU"),
                     (NAV, (1, True), "NU"), (NAV, (-1, 0), "UU"), (15, (1, 0), "UU"),
                     (NAV, (0, 0), "ZZ"), (NAV, (0,), "UU")):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                target(*args)

    def test_exact_neutral_lot_and_cap_from_one_micro_below(self):
        self.assertEqual(target(400_000_000, (3, 0), "ND"), (3, 0))
        self.assertEqual(target(399_999_999, (3, 0), "ND"), (2, 0))
        self.assertEqual(target(100_000_000, (0, 0), "UU"), (1, 0))
        self.assertEqual(target(99_999_999, (0, 0), "UU"), (0, 0))

    def test_equal_probabilities_give_diagonal_population_variance(self):
        returns = {"U": (F(2, 100), F(4, 100)), "N": (F(-2, 100), F(2, 100)),
                   "D": (F(-4, 100), F(-2, 100))}
        weights = (F(1, 11), F(1, 13))
        for a, b in product("UND", repeat=2):
            outcomes = [weights[0]*x + weights[1]*y for x, y in product(returns[a], returns[b])]
            mean = sum(outcomes)/4
            variance = sum((x-mean)**2 for x in outcomes)/4
            expected = sum(w**2 * (F(1, 2500) if code == "N" else F(1, 10_000))
                           for w, code in zip(weights, (a, b)))
            self.assertEqual(variance, expected)

    def test_every_staircase_interval_including_the_closed_endpoint(self):
        rows = staircase()
        self.assertEqual((len(rows), rows[0]["risk_right"], rows[-1]["risk_right"]), (314, F(15, 2), 20))
        self.assertEqual(target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, F(15, 2))[1], 500)
        self.assertEqual(target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, F(15, 2)+F(1, 10_000))[1], 499)
        self.assertEqual(target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, 8), (1000, 468))
        with self.assertRaisesRegex(ValueError, "^STOP"):
            target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, 10.0)
        for index, row in enumerate(rows):
            left, right = row["risk_left"], row["risk_right"]
            if index:
                self.assertEqual(rows[index-1]["risk_right"], left)
                self.assertFalse(row["left_included"])
            for risk in ((left+right)/2, right):
                self.assertEqual(target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, risk),
                                 (row["quantity_a"], row["quantity_b"]))


class ArchiveTests(unittest.TestCase):
    def test_missing_snapshot_is_unknown_but_absent_key_in_known_empty_month_is_zero(self):
        m = month_index("2001-02")
        archive = synthetic(m)
        archive.features.pop(m-5)
        self.assertEqual((pool_at(archive, m).size, pool_at(archive, m).history_reason),
                         (None, "NO_DATED_HISTORY"))
        archive.dates[m-5] = Calendar(day1(m-5), 0, None, True)
        archive.after.pop(m-5)
        known_empty = pool_at(archive, m)
        self.assertEqual((known_empty.p, known_empty.size), (1, 0))
        self.assertEqual(known_empty.history_status, "OK")

    def test_spell_source_and_missing_end_flags_are_separate(self):
        m = month_index("2001-02")
        archive = synthetic(m)
        archive.after[m-2]["TEST"] = replace(archive.after[m-2]["TEST"], same_source_end=False)
        pool = pool_at(archive, m)
        self.assertEqual((pool.size, len(pool.one_source)), (1, 0))
        archive.features[m-2]["TEST"] = Feature("OTHER_SPELL", 253, 1, False)
        self.assertEqual(pool_at(archive, m).size, 0)
        archive.features[m-2]["TEST"] = Feature("SPELL", 253, 1, False)
        archive.after[m-2]["TEST"] = Outcome(None, True, True, True)
        self.assertEqual(pool_at(archive, m).size, 0)
        archive.after[m-2]["TEST"] = Outcome(day1(m-1), None, True, True)
        self.assertEqual(pool_at(archive, m).size, 0)

    def test_no_read_of_end_fields_at_the_signal_boundary(self):
        m = month_index("2001-02")
        archive = synthetic(m)

        class Later:
            month_end = day1(m)

            @property
            def adj_end(self):
                raise AssertionError("Прочитан исход на текущей дате")

        archive.after[m-2]["TEST"] = Later()
        self.assertEqual(pool_at(archive, m).size, 0)
        archive.after[m-2]["TEST"] = Outcome(day1(m-1), True, True, True)
        self.assertEqual(pool_at(archive, m).size, 1)

    def test_future_changes_and_cut1996_at_exact_start(self):
        class Bounded(dict):
            def __init__(self, data, maximum):
                super().__init__(data)
                self.maximum = maximum

            def get(self, key, default=None):
                if key > self.maximum:
                    raise AssertionError(f"Доступ к будущему {key}")
                return super().get(key, default)

        m = month_index("2001-02")
        archive = synthetic(m)
        old = pool_at(archive, m)
        for month in (m-1, m, m+1):
            archive.after[month] = {"TEST": Outcome(day1(m-2), False, False, False)}
        archive.features[m+1] = {"TEST": Feature("FUTURE_SPELL", 0, None, True)}
        guarded = replace(archive, features=Bounded(archive.features, m), after=Bounded(archive.after, m-2))
        self.assertEqual(pool_at(guarded, m), old)
        m1 = m-1
        self.assertIsNone(cut1996(pool_at(synthetic(m1), m1), m1))
        self.assertEqual(cut1996(old, m), old.keys)

    def test_duplicate_signal_series_key_is_stop(self):
        m = month_index("2001-02")
        row = dict(signal=day1(m).isoformat(), series="TEST")
        with self.assertRaisesRegex(ValueError, "^STOP: дубликат"):
            read_keyed([row, row], {m: Calendar(day1(m), 1, None, True)}, lambda row: None, "series")

    def test_longest_interval_keeps_identical_spells_and_does_not_cross_unknown_month(self):
        axis = list(range(10, 16))
        a, b, c = ("A", "A1"), ("B", "B1"), ("B", "B2")
        keys = [{a, b}, {a, b}, {a, c}, None, {a, c}, {a, c}]
        streaks, missing = streaks_for(keys)
        suffix = [supported_suffix(run, size=2) for run in streaks]
        self.assertEqual(suffix, [1, 2, 1, 0, 1, 2])
        self.assertEqual(missing, [0, 0, 0, 0, 1, 1, 1])
        self.assertEqual(longest_interval(axis, streaks, suffix, first=0, size=2), (0, 1, 2, (a, b)))
        self.assertEqual(longest_interval(axis, streaks, suffix, first=1, size=2), (4, 5, 2, (a, c)))


class PublishedArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        cls.archive = load(root)
        cls.result = analyze(cls.archive)

    def test_issued_controls_and_scope(self):
        months = self.result["months"]
        self.assertEqual((len(months), months[0]["return_month"], months[-1]["return_month"]), (600, "1972-01", "2021-12"))
        self.assertTrue(all(row["h60"] is None for row in months[:38]))
        self.assertEqual(months[38]["signal"][:7], "1975-02")
        self.assertTrue(all(row["h60"] >= 16 for row in months[38:]))
        self.assertEqual([w["h60_ready"] for w in self.result["windows"]], [300, 420, 480, 562])
        self.assertEqual([w["h60_one_source_ready"] for w in self.result["windows"]], [250, 359, 419, 501])
        self.assertEqual([w["h60_full_mask_ready"] for w in self.result["windows"]], [300, 311, 311, 311])

    def test_longest_witness_membership_and_independent_sliding_examples(self):
        reference = {(row["years"], row["mode"]): row for row in self.result["longest"]}
        self.assertEqual(reference[50, "h60"]["longest_months"], 562)
        self.assertEqual(reference[50, "h60"]["common_keys"], 47)
        self.assertEqual(reference[50, "h60_one_source"]["longest_months"], 239)
        self.assertEqual(reference[25, "h60_one_source"]["longest_months"], 182)
        self.assertEqual(reference[50, "h60_full_mask"]["longest_months"], 311)
        self.assertEqual(reference[50, "h60_one_source_full_mask"]["longest_months"], 182)
        for row in self.result["persistence_witnesses"]:
            start = month_index(row["first_return_month"])-1-self.result["axis"][0]
            stop = month_index(row["last_return_month"])-self.result["axis"][0]
            self.assertTrue(all((row["series"], row["spell"]) in keys for keys in
                                self.result["sets"][row["mode"]][start:stop]))
        for row in self.result["stable_windows"]:
            if row["mode"] == "h60_one_source" and row["years"] == 50 and row["decisions"] == 120:
                start = month_index(row["first_signal"])-self.result["axis"][0]
                block = self.result["sets"][row["mode"]][start:start+120]
                expected = None if None in block else len(set.intersection(*(set(keys) for keys in block)))
                self.assertEqual(row["common_series_same_spell"], expected)

    def test_prefix_replay_uses_no_future_on_three_dates(self):
        self.assertEqual([w["status"] for w in self.result["prefix_checks"]], ["PASS"]*3)


if __name__ == "__main__":
    unittest.main()
