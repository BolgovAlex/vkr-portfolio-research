import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from itertools import combinations
from pathlib import Path

from analysis_r101 import analyze, coverage, threshold, transition
from archive import Archive, Cohort, Label, flag, load, month_index, month_text, read_security_rows, utc
from joint_pool import LOOKBACKS, equity_cap, pool_at, rank_cap, required_replacements


TARGET = month_index("2021-11")
KEYS = tuple(f"ZZ.{n:02d}" for n in range(16))


def snapshot(month, count=len(KEYS)):
    when = date.fromisoformat(f"{month_text(month)}-01")
    cutoff = datetime(when.year, when.month, 1, 23, tzinfo=timezone.utc)
    return Cohort(when, cutoff, "TEST", count, count)


def observed(month):
    endpoint = snapshot(month + 1).signal_date
    return Label("observed_archive_proxy", endpoint,
                 datetime(endpoint.year, endpoint.month, 1, 22, tzinfo=timezone.utc))


def synthetic(groups, current=KEYS):
    groups = {**groups, TARGET: current}
    return Archive(
        (), {month: snapshot(month, len(keys)) for month, keys in groups.items()},
        {month: dict.fromkeys(keys, True) for month, keys in groups.items()},
        {month: dict.fromkeys(keys, observed(month)) for month, keys in groups.items() if month < TARGET},
        {}, {},
    )


def full_history(length):
    return synthetic(dict.fromkeys(range(TARGET-length-1, TARGET-1), KEYS))


class PoolTests(unittest.TestCase):
    def test_calendar_end_lag_and_extent_of_the_consecutive_suffix(self):
        archive = full_history(60)
        result = pool_at(archive, TARGET)
        self.assertEqual(result.history_end, TARGET-2)
        self.assertEqual(len(result.members), 16)
        self.assertTrue(all(m.known_months == 60 and m.gap_month == TARGET-62 for m in result.members))
        self.assertTrue(all(result.keys(w) == frozenset(KEYS) for w in LOOKBACKS))
        self.assertNotIn(TARGET-1, archive.features)
        self.assertNotIn(TARGET, archive.labels)

    def test_cutoff_equality_is_not_mature_even_with_timezone_offset(self):
        archive = full_history(12)
        signal = archive.cohorts[TARGET]
        section = archive.labels[TARGET-2]
        same_time = utc("2021-11-02T00:00:00+01:00")
        self.assertEqual(same_time, signal.cutoff)
        section[KEYS[0]] = replace(section[KEYS[0]], available_at=same_time)
        result = pool_at(archive, TARGET)
        self.assertNotIn(KEYS[0], result.keys(12))
        self.assertEqual(result.members[0].gap_reason, "NO_MATURE_LABEL_AS_OF")
        section[KEYS[0]] = replace(section[KEYS[0]], available_at=same_time-timedelta(microseconds=1))
        self.assertIn(KEYS[0], pool_at(archive, TARGET).keys(12))
        section[KEYS[0]] = replace(section[KEYS[0]], available_at=same_time+timedelta(microseconds=1))
        self.assertNotIn(KEYS[0], pool_at(archive, TARGET).keys(12))
        with self.assertRaisesRegex(ValueError, "Часовой пояс отсутствует"):
            utc("2021-11-01T23:00:00")

    def test_missing_historical_price7_and_missing_labels_stop_only_the_key(self):
        archive = full_history(12)
        month = TARGET-5
        archive.features[month][KEYS[0]] = False
        archive.labels[month].pop(KEYS[1])
        archive.labels[month][KEYS[2]] = replace(archive.labels[month][KEYS[2]], end_date=None)
        archive.features[month].pop(KEYS[3])
        archive.labels[month][KEYS[4]] = replace(
            archive.labels[month][KEYS[4]], status="quarantine_issue_boundary"
        )
        result = pool_at(archive, TARGET)
        self.assertEqual([m.known_months for m in result.members[:6]], [3, 3, 3, 3, 3, 12])
        self.assertEqual([m.gap_reason for m in result.members[:5]], [
            "HISTORICAL_PRICE7_UNCONFIRMED", "NO_MATURE_LABEL_AS_OF", "NO_MATURE_LABEL_AS_OF",
            "HISTORICAL_KEY_ABSENT", "NO_MATURE_LABEL_AS_OF",
        ])
        self.assertEqual(len(result.keys(12)), 11)

    def test_unavailable_label_payload_is_never_read(self):
        archive = full_history(12)
        cutoff = archive.cohorts[TARGET].cutoff

        class Unavailable:
            available_at = cutoff + timedelta(microseconds=1)

            @property
            def status(self):
                raise AssertionError("Содержание поздней версии прочитано")

            @property
            def end_date(self):
                raise AssertionError("Конец периода поздней версии прочитан")

        archive.labels[TARGET-2][KEYS[0]] = Unavailable()
        result = pool_at(archive, TARGET)
        self.assertNotIn(KEYS[0], result.keys(12))
        self.assertEqual(result.members[0].gap_reason, "NO_MATURE_LABEL_AS_OF")

    def test_unknown_current_snapshot_and_partial_current_flags(self):
        archive = full_history(12)
        self.assertEqual(pool_at(archive, TARGET+1).status, "UNKNOWN")
        self.assertIsNone(pool_at(archive, TARGET+1).keys(12))
        archive.features[TARGET][KEYS[0]] = None
        archive.features[TARGET].pop(KEYS[1])
        archive.features[TARGET][KEYS[2]] = False
        pool = pool_at(archive, TARGET)
        self.assertEqual((pool.status, pool.current_price7_unknown, len(pool.keys(12))), ("PARTIAL", 2, 13))
        self.assertEqual(threshold(13, 16, pool.status), "UNKNOWN")
        self.assertEqual(threshold(13, 8, pool.status), "PASS")
        self.assertEqual(threshold(13, 16, "OK"), "STOP")

    def test_no_read_of_current_outcomes_or_future_snapshots(self):
        class Bounded(dict):
            def __init__(self, data, latest):
                super().__init__(data)
                self.latest = latest

            def get(self, key, default=None):
                if key > self.latest:
                    raise AssertionError(f"Доступ за отсечкой {key}")
                return super().get(key, default)

        archive = full_history(60)
        original = pool_at(archive, TARGET)
        for month in (TARGET-1, TARGET, TARGET+1):
            archive.labels[month] = {KEYS[0]: Label("quarantine_issue_boundary", None, None)}
        archive.cohorts[TARGET+1] = snapshot(TARGET+1)
        archive.features[TARGET+1] = dict.fromkeys(KEYS, False)

        protected = replace(
            archive, cohorts=Bounded(archive.cohorts, TARGET), features=Bounded(archive.features, TARGET),
            labels=Bounded(archive.labels, TARGET-2),
        )
        self.assertEqual(pool_at(protected, TARGET), original)
        archive.features.pop(TARGET+1)
        archive.cohorts.pop(TARGET+1)
        for month in (TARGET-1, TARGET, TARGET+1):
            archive.labels.pop(month)
        self.assertEqual(pool_at(archive, TARGET), original)

    def test_sixteen_each_month_is_not_a_joint_pool(self):
        a = tuple(f"ZZ-A.{n:02d}" for n in range(16))
        b = tuple(f"ZZ-B.{n:02d}" for n in range(16))
        old = {m: a if m < TARGET-7 else b for m in range(TARGET-13, TARGET-1)}
        archive = synthetic(old, a+b)
        self.assertTrue(all(len(archive.features[m]) == 16 for m in old))
        self.assertEqual(len(pool_at(archive, TARGET).keys(12)), 0)

    def test_duplicate_signal_key_is_rejected(self):
        row = dict(signal_date=snapshot(TARGET).signal_date.isoformat(), security_id="ZZ", price7="1")
        with self.assertRaisesRegex(ValueError, "Дубликат SIGNAL"):
            read_security_rows([row, row], {TARGET: snapshot(TARGET)}, "SIGNAL", lambda r: flag(r["price7"]))

    def test_weight_geometry_rank_and_tight_replacement_bound(self):
        self.assertEqual([rank_cap(L) for L in LOOKBACKS], [11, 16, 16, 16])
        self.assertEqual([equity_cap(n) for n in (0, 7, 8, 16)], [0, Fraction(7, 10), Fraction(4, 5), 1])
        p, q = {1, 2, 3, 4}, {3, 4, 5, 6}
        minimum = min(len(set(x)-set(y)) for x in combinations(p, 3) for y in combinations(q, 3))
        self.assertEqual(required_replacements(len(p & q), width=3), minimum)
        unavailable = transition(TARGET-1, TARGET, 12, frozenset(KEYS), frozenset(KEYS[:15]), dict.fromkeys(KEYS, True))
        self.assertEqual(unavailable["replacements_status"], "NOT_APPLICABLE")
        self.assertIsNone(unavailable["minimum_replacements"])

    def test_full_return_years_and_equal_length_tie(self):
        dec = month_index("1999-12")
        complete = coverage(list(range(dec, dec+12)), 12)
        self.assertEqual((complete["complete_return_years"], complete["complete_target_sequences"]), ([2000], 1))
        broken = coverage([dec, dec+1, dec+4, dec+5], 12)
        self.assertEqual((broken["longest_months"], broken["longest_first"], broken["complete_return_years"]),
                         (2, "1999-12", []))


class PublishedArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[5]
        cls.archive = load(root)
        cls.result = analyze(cls.archive)

    def test_calendar_scope_and_longest_spans(self):
        rows = self.result["months"]
        self.assertEqual(len(rows), 600)
        self.assertEqual((rows[0]["month"], rows[-1]["month"], rows[-1]["return_month"]),
                         ("1971-12", "2021-11", "2021-12"))
        self.assertIsNone(rows[0]["joint60"])
        self.assertEqual(rows[0]["status"], "UNKNOWN")
        self.assertEqual(len(self.result["pool"]), 63_968)
        for window, required in zip(self.result["windows"], (300, 420, 480, 600)):
            self.assertEqual((window["market_status"], window["required"], window["dated_months"]),
                             ("UNKNOWN", required, 263))
            self.assertEqual(tuple(window[f"joint{L}"] for L in LOOKBACKS), (236, 218, 203, 175))
            self.assertEqual(window["market_years_run_in_r101"], 0)
        stat = self.result["window_stats"][0]["joint"]
        self.assertEqual((stat[36]["runs"], stat[36]["longest_months"]), (2, 202))
        self.assertEqual((stat[60]["first"], stat[60]["last"], stat[60]["longest_months"]),
                         ("2007-05", "2021-11", 175))
        self.assertEqual(stat[60]["complete_return_years"], list(range(2008, 2022)))

    def test_real_pool_matches_direct_intersection_of_all_sixty_months(self):
        month = month_index("2007-05")
        cutoff = self.archive.cohorts[month].cutoff
        history_sets = []
        for h in range(month-61, month-1):
            history_sets.append({
                key for key, price7 in self.archive.features[h].items() if price7
                and self.archive.labels[h][key].status in ("observed_archive_proxy", "observed_saved_snapshot_proxy")
                and self.archive.labels[h][key].end_date is not None
                and self.archive.labels[h][key].available_at is not None
                and self.archive.labels[h][key].available_at < cutoff
            })
        expected = set(self.archive.features[month]).intersection(*history_sets)
        self.assertEqual(pool_at(self.archive, month).keys(60), expected)
        self.assertGreaterEqual(len(expected), 16)

    def test_real_retrospective_selection_would_remove_admitted_months(self):
        transitions = self.result["transition_stats"]
        first = transitions[12]["future_snapshot_examples"][0]
        self.assertEqual((first["previous_month"], first["month"], first["prev_joint"],
                          first["joint"], first["overlap"], first["retained_if_future_snapshot"],
                          first["minimum_replacements"]),
                         ("2002-04", "2002-05", 16, 17, 14, 15, 2))
        self.assertEqual(transitions[12]["switches_with_forced_replacements"], 2)
        self.assertEqual((transitions[60]["both_width16"], transitions[60]["maximum_minimum_replacements"]), (174, 0))

    def test_both_pools_and_first_missing_reason_are_stable_on_real_prefixes(self):
        proofs = self.result["prefix_witnesses"]
        self.assertEqual([result["status"] for result in proofs], ["PASS", "PASS", "PASS"])
        self.assertTrue(all(len(check["sorted_key_sha256"]) == 4 for check in proofs))


if __name__ == "__main__":
    unittest.main()
