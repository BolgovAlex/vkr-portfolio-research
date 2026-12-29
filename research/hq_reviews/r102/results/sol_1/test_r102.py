import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

from analysis_r102 import analyze, coverage
from archive import Archive, Calendar, Feature, Outcome, load, month_index, month_text, read_keyed
from joint_pool import attaining_slots, counts_of_places, p_status, pool_at


TARGET = month_index("2005-02")
KEY = "TEST_SERIES"
SPELL = "TEST_PERIOD_A"


def day1(month):
    return date.fromisoformat(month_text(month) + "-01")


def synthetic(n=60, month=TARGET, first_spell=SPELL, last_spell=SPELL):
    months = range(month-n-1, month-1)
    dates = {m: Calendar(day1(m), 1) for m in months}
    dates[month] = Calendar(day1(month), 1)
    series = {m: {KEY: Feature(first_spell, 253, 1, False)} for m in months}
    series[month] = {KEY: Feature(last_spell, 253, 1, False)}
    after = {m: {KEY: Outcome(day1(m+1), True, True, True)} for m in months}
    return Archive((), dates, series, after, {})


class PoolTests(unittest.TestCase):
    def test_exact_p_and_unknown_inputs(self):
        self.assertEqual(p_status(Feature(SPELL, 253, 3, False)), (True, None))
        self.assertEqual(p_status(Feature(SPELL, 252, 1, False)), (False, "SHORT_ADJUSTED_HISTORY"))
        self.assertEqual(p_status(Feature(SPELL, 253, 1, True)), (False, "CONFLICT"))
        self.assertEqual(p_status(Feature(SPELL, None, 1, False)), (None, "P_UNCONFIRMED"))

    def test_exact_calendar_support_and_shared_history(self):
        archive = synthetic(n=59)
        member = pool_at(archive, TARGET).members[0]
        self.assertEqual((member.base.length, member.base.block_month), (59, TARGET-61))
        self.assertEqual([member.base.supports(n) for n in (12, 24, 36, 60)], [True, True, True, False])
        self.assertNotIn(TARGET-1, archive.series)
        self.assertIn((KEY, SPELL), pool_at(synthetic(), TARGET).keys(60))

    def test_require_the_key_and_price_condition_in_old_snapshot(self):
        archive = synthetic()
        archive.series[TARGET-5][KEY] = Feature(SPELL, 252, 1, False)
        member = pool_at(archive, TARGET).members[0]
        self.assertEqual((member.base.length, member.base.reason), (3, "PAST_SHORT_ADJUSTED_HISTORY"))
        archive.series[TARGET-5].clear()
        result = pool_at(archive, TARGET).members[0].base
        self.assertEqual((result.length, result.reason, result.status), (3, "PAST_SERIES_UNCONFIRMED", "UNKNOWN"))
        archive.series.pop(TARGET-5)
        self.assertEqual(pool_at(archive, TARGET).members[0].base.reason, "PAST_SNAPSHOT_UNKNOWN")

    def test_relaxed_spell_cannot_waive_membership_at_the_old_end(self):
        archive = synthetic(last_spell="TEST_PERIOD_B")
        member = pool_at(archive, TARGET).members[0]
        self.assertEqual((member.base.length, member.base.reason), (0, "DIFFERENT_SPELL"))
        self.assertEqual(member.no_spell.length, 60)
        m = TARGET-2
        archive.after[m][KEY] = replace(archive.after[m][KEY], member_end=False)
        self.assertEqual(pool_at(archive, TARGET).members[0].no_spell.reason, "PAST_MEMBER_END_FALSE")

    def test_source_filter_checks_current_history_and_each_mature_end(self):
        archive = synthetic()
        m = TARGET-2
        archive.after[m][KEY] = replace(archive.after[m][KEY], same_source_end=False)
        member = pool_at(archive, TARGET).members[0]
        self.assertEqual((member.base.length, member.one_source.reason), (60, "PAST_END_SOURCE_CHANGED"))
        archive.series[m][KEY] = replace(archive.series[m][KEY], sources253=2)
        member = pool_at(archive, TARGET).members[0]
        self.assertEqual(member.one_source.reason, "PAST_NOT_ONE_SOURCE")
        archive.series[TARGET][KEY] = replace(archive.series[TARGET][KEY], sources253=None)
        member = pool_at(archive, TARGET).members[0]
        self.assertEqual((member.one_source.reason, member.one_source.status), ("CURRENT_SOURCE_UNKNOWN", "UNKNOWN"))

    def test_outcome_strict_end_and_blank_values(self):
        archive = synthetic()
        m = TARGET-2
        archive.after[m][KEY] = Outcome(None, True, True, True)
        result = pool_at(archive, TARGET).members[0].base
        self.assertEqual((result.length, result.reason, result.status), (0, "PAST_END_UNKNOWN", "UNKNOWN"))

        class Unavailable:
            month_end = day1(TARGET)

            @property
            def adj_end(self):
                raise AssertionError("Исход одной даты с сигналом прочитан")

            @property
            def member_end(self):
                raise AssertionError("Флаг одной даты с сигналом прочитан")

        archive.after[m][KEY] = Unavailable()
        result = pool_at(archive, TARGET).members[0].base
        self.assertEqual((result.length, result.reason), (0, "PAST_END_NOT_BEFORE_SIGNAL"))
        archive.after[m][KEY] = Outcome(day1(TARGET-1), None, True, True)
        self.assertEqual(pool_at(archive, TARGET).members[0].base.reason, "PAST_END_FLAGS_UNKNOWN")

    def test_remove_and_change_future_without_reading_it(self):
        class Bounded(dict):
            def __init__(self, content, latest):
                super().__init__(content)
                self.latest = latest

            def get(self, key, default=None):
                if key > self.latest:
                    raise AssertionError(f"Доступ к будущему {key}")
                return super().get(key, default)

        archive = synthetic()
        expected = pool_at(archive, TARGET)
        for month in (TARGET-1, TARGET, TARGET+1):
            # Даты в заглушках намеренно делают исходы похожими на доступные
            archive.after[month] = {KEY: Outcome(day1(TARGET-2), False, False, False)}
        archive.dates[TARGET+1] = Calendar(day1(TARGET+1), 1)
        archive.series[TARGET+1] = {KEY: Feature("TEST_PERIOD_B", 0, None, True)}
        guarded = replace(
            archive, dates=Bounded(archive.dates, TARGET), series=Bounded(archive.series, TARGET),
            after=Bounded(archive.after, TARGET-2),
        )
        self.assertEqual(pool_at(guarded, TARGET), expected)
        trimmed = replace(archive, after={m: rows for m, rows in archive.after.items() if m <= TARGET-2})
        self.assertEqual(pool_at(trimmed, TARGET), expected)

    def test_cut2000_and_duplicate_and_missing_snapshot(self):
        january = month_index("2005-01")
        before = synthetic(month=january)
        member = pool_at(before, january).members[0]
        self.assertEqual(member.base.length, 60)
        self.assertEqual((member.cut2000.length, member.cut2000.reason), (59, "CUT_BEFORE_2000"))
        start = month_index("2000-01")
        truncated = replace(before, series={m: rows for m, rows in before.series.items() if m >= start},
                            after={m: rows for m, rows in before.after.items() if m >= start})
        self.assertEqual(pool_at(truncated, january).members[0].base.length, member.cut2000.length)
        self.assertEqual(pool_at(synthetic(), TARGET).members[0].cut2000.length, 60)
        archive = synthetic()
        self.assertIsNone(pool_at(archive, TARGET+1).keys(60))
        row = dict(signal=day1(TARGET).isoformat(), series=KEY)
        with self.assertRaisesRegex(ValueError, "Дубликат series"):
            read_keyed([row, row], archive.dates, lambda _row: None, "series")


class PlaceTests(unittest.TestCase):
    def test_one_distinct_place_changes_across_many_decisions(self):
        shared = {(f"COMMON_{n}", "A") for n in range(15)}
        pools = [shared | {("REENTRY", "A" if n % 2 else "B")} for n in range(12)]
        self.assertEqual(counts_of_places(pools), (15, 15, 1, "OK"))
        assignment = attaining_slots(pools)
        self.assertTrue(all(set(choice) == pool for choice, pool in zip(assignment, pools)))
        switched = sum(len({choice[i] for choice in assignment}) > 1 for i in range(16))
        self.assertEqual(switched, 1)

    def test_insufficient_and_unknown_are_distinct(self):
        p = {("A", "A")}
        self.assertEqual(counts_of_places([p, p]), (1, None, None, "NOT_APPLICABLE"))
        self.assertEqual(counts_of_places([p, None]), (None, None, None, "UNKNOWN"))
        self.assertIsNone(attaining_slots([p, p]))

    def test_coverage_counts_return_calendar_and_selects_earliest_tie(self):
        first = month_index("1999-12")
        extent = coverage(list(range(first, first+12)), target=12)
        self.assertEqual((extent["full_return_years"], extent["complete_target_sequences"]), ([2000], 1))
        tied = coverage([first, first+1, first+4, first+5], target=12)
        self.assertEqual((tied["longest_from"], tied["longest_months"]), ("1999-12", 2))


class PublishedArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        cls.archive = load(root)
        cls.result = analyze(cls.archive)

    def test_early_rows_and_long_horizon_coverage(self):
        self.assertEqual(len(self.result["months"]), 300)
        self.assertEqual(len(self.result["earlier_months"]), 300)
        self.assertEqual([r["dated_membership_months"] for r in self.result["windows"]], [300, 311, 311, 311])
        start = self.result["months"][0]
        self.assertEqual((start["month"], start["return_month"], start["p_count"], start["h60"]),
                         ("1996-12", "1997-01", 211, 0))
        first = self.result["first_signal_history"][-1]
        self.assertEqual((first["dated_membership_months"], first["membership_months_missing"],
                          first["max_supported_suffix"]), (10, 50, 10))
        early = self.result["months"][:37]
        self.assertEqual(sum(r["rows"] for r in early), 18_114)
        self.assertEqual(sum(r["p_count"] for r in early), 8_664)
        self.assertEqual([sum(r[f"h{n}"] >= 16 for r in early) for n in (12, 24, 36, 60)], [35, 23, 11, 0])

    def test_readiness_and_independent_effects(self):
        variants = self.result["horizon_details"][25]["variants"]
        self.assertEqual((variants["h60"]["months"], variants["h60"]["first"],
                          variants["h60"]["longest_months"], len(variants["h60"]["full_return_years"])),
                         (250, "2001-02", 250, 20))
        self.assertEqual(variants["h60"], variants["h60_no_spell"])
        self.assertTrue(all(row["keys_added_by_no_spell"] == 0 for row in self.result["base_differences"]))
        self.assertEqual((variants["h60_one_source"]["months"], variants["h60_one_source"]["first"]),
                         (184, "2006-08"))
        self.assertEqual((variants["h60_cut2000"]["months"], variants["h60_cut2000"]["first"]),
                         (202, "2005-02"))

    def test_adjacent_and_rolling_examples_are_attained(self):
        self.assertEqual((len(self.result["adjacent"]), len(self.result["rolling12"])), (299, 289))
        for name, count, minimum in (("adjacent", 249, 193), ("rolling12", 239, 189)):
            valid = [row for row in self.result[name] if row["status"] == "OK"]
            self.assertEqual(len(valid), count)
            self.assertEqual(min(row["common_series_same_spell"] for row in valid), minimum)
            self.assertTrue(all(row["min_changed_places"] == 0 for row in valid))
        example_count = {"adjacent": 2*16, "rolling12": 12*16}
        for name, total in example_count.items():
            items = [r for r in self.result["place_examples"] if r["example"] == name]
            self.assertEqual(len(items), total)
            by_slot = {}
            for row in items:
                key = (row["series"], row["spell"])
                by_slot.setdefault(row["place"], set()).add(key)
                candidate = pool_at(self.archive, month_index(row["month"])).keys(60)
                self.assertIn(key, candidate)
            self.assertTrue(all(len(keys) == 1 for keys in by_slot.values()))

    def test_three_proof_cases_certify_deletion_of_the_future(self):
        proofs = self.result["prefix_checks"]
        self.assertEqual([r["status"] for r in proofs], ["PASS", "PASS", "PASS"])


if __name__ == "__main__":
    unittest.main()
