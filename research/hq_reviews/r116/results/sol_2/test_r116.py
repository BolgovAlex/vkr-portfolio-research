"""Авторские проверки дневной оценки, границ и исходного потока S04."""

import csv
from fractions import Fraction
import gzip
from importlib.util import module_from_spec, spec_from_file_location
import inspect
from pathlib import Path
import tempfile
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api, daily, run = [load(name) for name in ("api", "daily", "run")]


def _path(date, *, signal="2019-12-31", issue="7", old="10.01", quote="OK", basis="0", factor="1"):
    return dict(signal=signal, issue=issue, date=date, old=old, quote=quote, factor=factor,
                basis_failure=basis, cash_failure="0")


def _patch(date, *, issue="7", main="", cta_first="", reason="CTA_VS_PATH"):
    return dict(date=date, issue=issue, main=main, cta_first=cta_first, reason=reason, aux_disagrees="0")


def _event(date, *, signal="2019-12-31", status="unresolved_basis_distribution_or_multiple_actions",
           basis="1", factor="1", entry="0"):
    return dict(signal=signal, issue="7", date=date, entry=entry, kind="splits", status=status,
                factor=factor, basis_failure=basis, cash_failure="0", cash="", due="", fix="", fix_due="")


def _write(path, fields, rows):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _source(folder, paths, events=(), patches=()):
    folder.mkdir(exist_ok=True)
    _write(folder / "paths.csv.gz", daily.PATH_FIELDS, paths)
    _write(folder / "events.csv.gz", daily.EVENT_FIELDS, events)
    _write(folder / "overlay.csv", daily.PATCH_FIELDS, patches)


class CarryTests(unittest.TestCase):
    def test_api_and_single_old_path(self):
        self.assertEqual(tuple(inspect.signature(api.carry).parameters), ("rows", "patch", "units_known"))
        row = _path("2020-01-02")
        expected = dict(main=Fraction(1001, 100), cta_first=Fraction(1001, 100), usable=True, usable_cta=True)
        self.assertEqual(api.carry([row], None, True), expected)
        self.assertEqual(api.carry([row], None, False), dict(expected, usable=False, usable_cta=False))

    def test_common_price_uses_same_date_only_and_is_order_independent(self):
        first = _path("2020-02-03", old="", quote="BAR")
        second = _path("2020-02-03", signal="2020-01-31", old="12.345")
        expected = dict(main=Fraction(2469, 200), cta_first=Fraction(2469, 200), usable=True, usable_cta=True)
        self.assertEqual(api.carry([first, second], None, True), expected)
        self.assertEqual(api.carry([second, first], None, True), expected)
        conflict = dict(first, old="12.344", quote="OK")
        self.assertEqual(api.carry([conflict, second], None, True),
                         dict(main=None, cta_first=None, usable=False, usable_cta=False))

    def test_blank_patch_refuses_original_price_and_units_unknown_preserves_numeric(self):
        row = _path("2020-01-02")
        replacement = _patch("2020-01-02", main="", cta_first="9.995")
        expected = dict(main=None, cta_first=Fraction(1999, 200), usable=False, usable_cta=True)
        self.assertEqual(api.carry([row], replacement, True), expected)
        self.assertEqual(api.carry([row], replacement, False), dict(expected, usable_cta=False))

    def test_conflicting_keys_invalid_group_price_and_boolean(self):
        row = _path("2020-02-03")
        probes = (
            ([], None, True),
            ([row, row], None, True),
            ([row, dict(row, issue="8", signal="2020-01-31")], None, True),
            ([row, _path("2020-02-04", signal="2020-01-31")], None, True),
            ([row], _patch("2020-02-04"), True),
            ([row], _patch("2020-02-03", issue="8"), True),
            ([row], {}, True),
            ([row], None, 1),
            ([dict(row, old="0")], None, True),
            ([dict(row, old="inf")], None, True),
        )
        for args in probes:
            with self.subTest(args=args), self.assertRaises(ValueError):
                api.carry(*args)


class StreamTests(unittest.TestCase):
    def test_price_return_and_sticky_unit_break_on_own_path(self):
        old = (
            _path("2020-01-02"),
            _path("2020-01-03", old="", quote="BAR"),
            _path("2020-01-06", old="10.25"),
            _path("2020-01-07", old="", quote="BASIS", basis="1"),
            _path("2020-02-03", old="", quote="BASIS"),
        )
        new = (
            _path("2020-02-03", signal="2020-01-31", old="12.50"),
            _path("2020-02-04", signal="2020-01-31", old="6.30", factor="2"),
        )
        events = (_event("2020-01-07"), _event("2020-02-04", signal="2020-01-31", basis="0", factor="2",
                                               status="quantity_split_with_document"))
        patch = _patch("2020-02-03", main="12.50", cta_first="12.50", reason="CTA_GAP")
        with tempfile.TemporaryDirectory() as temp:
            top = Path(temp)
            source = top / "full"
            _source(source, [*old, *new], events, (patch,))
            rows = list(daily.stream(source, api))
            self.assertEqual([x["status"][1] for x in rows],
                             ["READY", "PRICE", "READY", "PRICE_AND_UNIT", "UNIT", "READY", "READY"])
            self.assertEqual(rows[4]["unit_break"], ("2020-01-07", "UNIT_EVENT"))
            self.assertEqual(rows[4]["prices"], (None, Fraction("12.50"), Fraction("12.50")))
            self.assertFalse(rows[4]["units_known"])
            self.assertIsNone(rows[5]["unit_break"])
            self.assertIsNone(rows[6]["unit_break"])
            prefix = top / "prefix"
            _source(prefix, [*old, new[0]], events[:1], (patch,))
            shortened = list(daily.stream(prefix, api))
            self.assertEqual(shortened, rows[:-1])
            poisoned = top / "future"
            _source(poisoned, [*old, new[0], dict(new[1], old="invalid")], events,
                    (patch, _patch("2020-02-04", main="invalid")))
            self.assertEqual(list(daily.stream(poisoned, api, through="2020-02-03")), shortened)

    def test_track_splits_spans_and_dates_of_actual_recoveries(self):
        track = run.Track()
        track.observe("2020-01-02", "READY", "", False)
        track.observe("2020-01-03", "PRICE", "NO_MARK", True)
        track.observe("2020-01-06", "READY", "", True)
        track.observe("2020-01-08", "READY", "", False)
        self.assertEqual(track.first_bad, ("2020-01-03", "PRICE", "NO_MARK"))
        self.assertEqual(track.ready_days, 3)
        self.assertEqual(track.recoveries, ["2020-01-06"])
        self.assertEqual(track.runs, [[day, day, 1] for day in ("2020-01-02", "2020-01-06", "2020-01-08")])


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary = run.calculate(REPO)

    def test_panel_coverage_and_terminal_paths(self):
        self.assertEqual(self.summary["input_counts"],
                         dict(rows=688850, keys=658081, paths=31336, issues=423, shared=30769, events=9243))
        self.assertEqual(self.summary["coverage"], dict(COMPLETE=31001, CENSORED=335, INCOMPLETE=0,
                                                       unit_unknown_paths=97))
        counts = self.summary["path_methods"]
        self.assertEqual([counts[m]["observed_ready"] for m in daily.METHODS], [31236, 30938, 30976])
        self.assertEqual([counts[m]["complete_ready"] for m in daily.METHODS], [30901, 30603, 30641])
        terminal = [row for row in self.tables["affected_paths"] if row["interval_status"] == "CENSORED"]
        self.assertEqual(len(terminal), 335)
        self.assertEqual({row["observed_rows"] for row in terminal}, {22})
        self.assertTrue(all(row["main_observed"] == "READY" and row["main_interval"] == "UNKNOWN" for row in terminal))

    def test_exact_transitions_and_end_without_new_path(self):
        membership = self.summary["path_membership"]["observed"]
        self.assertEqual(membership["old_to_main"], dict(KEPT=30937, GAINED=1, LOST=299, BLOCKED=99))
        self.assertEqual(membership["old_to_cta_first"], dict(KEPT=30975, GAINED=1, LOST=261, BLOCKED=99))
        self.assertEqual(membership["main_to_cta_first"], dict(KEPT=30938, GAINED=38, LOST=0, BLOCKED=360))
        self.assertEqual(self.summary["complete_without_next_path"],
                         dict(paths=232, old_last_ready=153, main_last_ready=153, cta_first_last_ready=153))
        gains = [row for row in self.tables["affected_paths"] if row["old_to_main"] == "GAINED"]
        self.assertEqual([(row["issue"], row["signal"], row["old_first_bad"]) for row in gains],
                         [(85, "2019-11-29", "2019-12-31")])

    def test_price_without_basis_and_dated_recovery_counts(self):
        totals = self.summary["daily_totals"]
        self.assertEqual((totals["old_ready"], totals["main_ready"], totals["cta_first_ready"]), (687609, 687251, 687320))
        self.assertEqual((totals["main_unit"], totals["main_price_and_unit"]), (302, 936))
        self.assertEqual((totals["old_returns"], totals["main_returns"], totals["cta_first_returns"]), (3, 182, 147))
        main = self.summary["daily_changes"]["main"]
        self.assertEqual((main["new_price_BAR"], main["new_price_BASIS"], main["rows_gained"], main["rows_lost"]),
                         (1, 302, 1, 359))
        self.assertEqual(self.summary["historical_NAV"], "UNKNOWN")
        self.assertEqual(self.summary["market_admission"], "STOP")


if __name__ == "__main__":
    unittest.main()
