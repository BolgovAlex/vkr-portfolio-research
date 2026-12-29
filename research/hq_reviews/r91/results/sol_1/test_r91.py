"""Авторские проверки полного регистра, закрытий и контракта экрана"""

from fractions import Fraction as Q
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from composition import Overlap, analyze, edges, longest_run, moves, overlap, window_stats
from inputs import (MANIFEST, MODELS, Book, Close, Diary, InputError, Session, Start, Window, confirmed_closes,
                    index_holdings, load)
from report import summary
from tables import SCREEN_FIELDS, all_tables, end_movements, percent, screen


ROOT = Path(__file__).resolve().parents[5]


def book(names: dict[str, int]) -> Book:
    return Book({}, names, Q(100_000), len(names), len(names), False)


def synthetic_start() -> Start:
    legs = (
        ({}, {}),
        ({"A": 1, "B": 2}, {"A": 2}),
        ({"A": 1}, {"A": 2}),
        ({"A": 1}, {"A": 2, "B": 1}),
        ({"A": 1}, {"C": 1}),
    )
    dates = ("2019-12-31", "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07")
    closes = tuple(Close(date, (book(right), book(left), book(right))) for date, (left, right) in zip(dates, legs, strict=True))
    return Start("2020", closes, (Window("0", 0, 1), Window("1", 1, 3), Window("12", 3, 4)))


class CompositionTests(unittest.TestCase):
    def test_jaccard_counts_only_positive_issues_and_leaves_empty_undefined(self):
        state = overlap({"A": 2, "B": 1000, "NO": 0}, {"B": 1, "C": 7, "NO": 0})
        self.assertEqual((state.common, state.union, state.result), (frozenset({"B"}), frozenset({"A", "B", "C"}), Q(1, 3)))
        self.assertIsNone(overlap({"NO": 0}, {}).result)
        self.assertFalse(overlap({}, {}).identical)
        self.assertEqual(overlap({"A": 1}, {}).result, 0)
        self.assertTrue(overlap({"A": 1}, {"A": 9}).identical)

    def test_moves_distinguish_replacement_and_resize(self):
        states = moves({"exit": 10, "up": 2, "down": 8, "same": 1, "zero": 0},
                       {"entry": 4, "up": 3, "down": 2, "same": 1, "zero": 0})
        values = {row.security_id: (row.before, row.after, row.kind) for row in states}
        self.assertEqual(values, {"down": (8, 2, "RETAINED_DECREASE"), "entry": (0, 4, "ENTRY"),
                                  "exit": (10, 0, "EXIT"), "same": (1, 1, "RETAINED_UNCHANGED"),
                                  "up": (2, 3, "RETAINED_INCREASE")})

    def test_equal_books_can_change_the_common_membership_simultaneously(self):
        a, b = frozenset({"A"}), frozenset({"B"})
        values = (a, a, b, b, None, a, a)
        equal = longest_run(values, 3, fixed=False)
        fixed = longest_run(values, 3, fixed=True)
        assert equal is not None and fixed is not None
        self.assertEqual((equal.start, equal.end, equal.closes), (3, 6, 4))
        self.assertEqual((fixed.start, fixed.end, fixed.closes), (3, 4, 2))
        self.assertIsNone(longest_run((None, None), 0, fixed=False))

    def test_window_excludes_the_start_includes_the_end_and_ignores_empty_union(self):
        equal = Overlap(frozenset({"A"}), frozenset({"A"}))
        empty = Overlap(frozenset(), frozenset())
        different = Overlap(frozenset({"A"}), frozenset({"B"}))
        stats = window_stats((equal, empty, different), Window("example", 0, 2))
        self.assertEqual((stats.closing_count, stats.known, stats.average), (2, 1, 0))
        self.assertEqual((stats.equal, stats.unequal), (0, 1))
        self.assertIsNone(window_stats((equal, empty), Window("example", 0, 1)).average)

    def test_both_edges_use_the_year_denominator(self):
        start = synthetic_start()
        row = edges(start, analyze([start])[0].pairs[0])
        self.assertEqual((row.total.average, row.core.average, row.head.average, row.tail.average),
                         (Q(1, 2), Q(3, 4), Q(1, 2), Q(0)))
        self.assertEqual((row.head_level, row.core_level, row.tail_level), (Q(1, 8), Q(3, 8), Q(0)))
        self.assertEqual((row.head_effect, row.tail_effect, row.gap), (Q(-1, 16), Q(-3, 16), Q(-1, 4)))
        self.assertEqual(row.tail_persistent, (frozenset(), frozenset()))


class InputTests(unittest.TestCase):
    def calendar(self):
        dates = {"2019": ("2018-12-31", "2019-01-02", "2019-01-03"),
                 "2020": ("2019-12-31",), "2021": ("2020-12-31",)}
        counts = {(year, date, model): int(date == "2019-01-02" and model == "B")
                  for year, values in dates.items() for date in values for model in MODELS}
        daily = {k: Diary(Q(100_000), n) for k, n in counts.items()}
        sessions = {k: Session(n, bool(n)) for k, n in counts.items()}
        return daily, sessions

    def test_missing_positive_post_does_not_become_a_certified_zero(self):
        daily, sessions = self.calendar()
        with self.assertRaisesRegex(InputError, "ожидаемых"):
            confirmed_closes(daily, sessions, {})

    def test_lost_pre_only_row_is_caught_even_when_post_count_matches(self):
        daily, sessions = self.calendar()
        first = ("2019", "2019-01-02", "B")
        exit_ = ("2019", "2019-01-03", "B")
        both = {first: ({}, {"A": 4}), exit_: ({"A": 4}, {})}
        verified = confirmed_closes(daily, sessions, both)
        self.assertEqual(verified["2019"][-1].books[1].post, {})
        with self.assertRaisesRegex(InputError, "предыдущего"):
            confirmed_closes(daily, sessions, {first: both[first]})

    def test_zero_union_row_and_duplicate_are_structural_errors(self):
        raw = dict(year="2020", date="2020-02-03", security_id="A", pre_H="0", post_H="0",
                   pre_B="0", post_B="0", pre_M="0", post_M="0")
        known = {("2020", "2020-02-03")}
        with self.assertRaisesRegex(InputError, "нулевая строка"):
            index_holdings([raw], known)
        present = dict(raw, pre_H="1")
        with self.assertRaisesRegex(InputError, "повтор"):
            index_holdings([present, present], known)

    def test_missing_manifest_records_stop(self):
        with TemporaryDirectory() as temp:
            output = Path(temp) / "output"
            command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("run.py").resolve()), temp, str(output)]
            process = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(process.returncode, 1)
            saved = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((saved["status"], saved["source"]), ("STOP", str(MANIFEST)))


class ProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.starts, cls.hashes = load(ROOT)
        cls.studies = analyze(cls.starts)

    def test_three_independent_starts_and_identical_calendar_date(self):
        self.assertEqual([len(start.closes) for start in self.starts], [253, 254, 253])
        self.assertEqual([len(start.boundaries) for start in self.starts], [14, 14, 14])
        old, new = self.starts[0].closes[-1], self.starts[1].closes[0]
        self.assertEqual((old.date, new.date), ("2019-12-31", "2019-12-31"))
        self.assertEqual([len(book.post) for book in old.books], [11, 8, 11])
        self.assertEqual([len(book.post) for book in new.books], [0, 0, 0])
        self.assertEqual(self.starts[1].closes[-1].date, "2020-12-31")

    def test_screen_exact_fields_order_and_date_end(self):
        rows = list(screen(self.studies))
        self.assertEqual(SCREEN_FIELDS, ("year", "window", "start", "end", "pair", "left_positions", "right_positions",
                                         "common", "union", "jaccard_pct"))
        self.assertEqual(len(rows), 135)
        keys = [(row[0], row[1], row[4]) for row in rows]
        expected = [(year, window, pair) for year in ("2019", "2020", "2021")
                    for window in ("YEAR", "CORE", *map(str, range(13))) for pair in ("B-H", "H-M", "B-M")]
        self.assertEqual(keys, expected)
        self.assertEqual(rows[0], ("2019", "YEAR", "2018-12-31", "2019-12-31", "B-H", 8, 11, 5, 14, "35.714285714"))
        self.assertEqual(rows[3][5:], rows[0][5:])

    def test_real_same_count_replacement_and_no_changes_after_last_package(self):
        start = self.starts[0]
        rows = end_movements(start, start.windows[1], 1)
        counts = {kind: sum(row.kind == kind for row in rows) for kind in ("ENTRY", "EXIT", "RETAINED_UNCHANGED")}
        self.assertEqual(counts, {"ENTRY": 6, "EXIT": 6, "RETAINED_UNCHANGED": 1})
        same = next(row for row in rows if row.kind == "RETAINED_UNCHANGED")
        self.assertEqual((same.security_id, same.before, same.after), ("CUSIP.29364G103", 116, 116))
        data = summary(self.studies, self.hashes)
        self.assertEqual(data["same_count_name_replacements"], 31)
        self.assertTrue(all(not any(row["tail_quantity_change_closes"].values()) for row in data["years"].values()))

    def test_full_and_core_means_equal_runs_and_tail_shift(self):
        case = self.studies[2]
        bh, hm, _ = case.pairs
        row = edges(case.start, bh)
        self.assertEqual((row.total.known, row.core.known, row.head.known, row.tail.known), (252, 230, 1, 21))
        self.assertEqual((percent(row.head_effect), percent(row.tail_effect), percent(row.gap)),
                         ("-0.008877854", "-1.674530180", "-1.683408034"))
        stat = hm.stats("YEAR")
        assert stat.equal_run is not None and stat.fixed_run is not None
        self.assertEqual((stat.equal_run.closes, stat.fixed_run.closes), (106, 22))
        self.assertTrue(all(edges(s.start, h).gap < 0 for s in self.studies for h in s.pairs))

    def test_named_tail_differences_persist_but_cash_open_is_undefined(self):
        self.assertTrue(all(history.daily[0].result is None for study in self.studies for history in study.pairs))
        for study in self.studies:
            for history in study.pairs:
                e = edges(study.start, history)
                self.assertEqual(e.tail.unequal, e.tail.closing_count)
                self.assertTrue(e.tail_persistent[0] or e.tail_persistent[1])
        payload = summary(self.studies, self.hashes)
        self.assertEqual((payload["boundaries_checked"], payload["post_count_checks"]), (126, 2280))
        self.assertEqual(payload["empty_union_in_daily"], {"status": "UNKNOWN", "reason": "EMPTY_UNION", "rows": 9})

    def test_tables_shapes_and_unique_keys(self):
        expected = {"screen": (135, 5), "boundary_counts": (126, 4), "boundary_positions": (None, 5),
                    "position_changes": (None, 6), "window_changes": (117, 5), "overlap_daily": (2280, 3),
                    "overlap_windows": (135, 5), "unchanged_book_runs": (18, 5), "edge_contributions": (9, 2)}
        for name, fields, records in all_tables(self.studies):
            with self.subTest(name=name):
                rows = list(records)
                count, prefix = expected[name]
                if count is not None:
                    self.assertEqual(len(rows), count)
                self.assertTrue(all(len(row) == len(fields) for row in rows))
                self.assertEqual(len({row[:prefix] for row in rows}), len(rows))


if __name__ == "__main__":
    unittest.main()
