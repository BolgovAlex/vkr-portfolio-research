import csv
from datetime import date
from fractions import Fraction
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zoneinfo import ZoneInfo

from coverage import EVENT_FIELDS, PATH_FIELDS, combine
from run import OUTCOME_FIELDS, contrasts, group_cross, known_value, load_holder_layer, load_outcomes, pair_date, pool, year_rows


def path(**overrides):
    return {
        "t": "425", "key": "TEST", "entry": "2007-06-01", "end": "2007-07-02",
        "quote_status": "conditional_nominal_vendor_close", "entry_event_status": "no_recorded_event",
        "path_status": "complete_conditional_holder_path",
        "unpriced_days": "0.0", "blocked_events": "0.0", "label_quarantine": "0",
        **overrides,
    }


def event(**overrides):
    return {
        "t": "425", "key": "TEST", "date": "2007-06-18", "event_type": "dividends",
        "event_status": "cash_amount_and_payable_supported", "payable_on": "2007-07-06",
        "cash_failure": "0", "basis_failure": "0",
        **overrides,
    }


class CombineTests(unittest.TestCase):
    def test_layers_can_be_observed_separately(self):
        self.assertEqual(combine("KNOWN", None, []), (True, "NO_LAYER", 0, 0, 0))
        self.assertEqual(combine("STATUS", path(), []), (False, "COMPLETE", 0, 0, 0))
        self.assertEqual(combine("NO_ROW", None, []), (False, "NO_LAYER", 0, 0, 0))

    def test_zero_flags_do_not_remove_event_row(self):
        self.assertEqual(combine("KNOWN", None, [event()]), (True, "NO_LAYER", 1, 0, 0))

    def test_events_do_not_change_holder_status_or_known_flag(self):
        cash = event(event_status="unresolved_cash_amount_or_payment", payable_on="", cash_failure="1")
        split = event(
            event_type="splits", event_status="unresolved_basis_distribution_or_multiple_actions",
            payable_on="", basis_failure="1",
        )
        self.assertEqual(combine("KNOWN", path(), [cash, split]), (True, "COMPLETE", 2, 1, 1))
        self.assertEqual(combine("KNOWN", path(label_quarantine="1"), [event()]), (True, "INCOMPLETE", 1, 0, 0))

    def test_right_censoring_does_not_remove_price(self):
        censored = path(path_status="censored_at_development_end", end="")
        self.assertEqual(combine("KNOWN", censored, []), (True, "CENSORED", 0, 0, 0))

    def test_unknown_status_or_key_conflict_raises(self):
        for state in ("UNKNOWN", "known", None, True):
            with self.subTest(state=state):
                with self.assertRaises(ValueError):
                    combine(state, None, [])
        for bad in (event(t="426"), event(key="OTHER")):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "несовпадающие"):
                    combine("KNOWN", path(), [bad])

    def test_import_by_path(self):
        source = Path(__file__).with_name("coverage.py").resolve()
        spec = importlib.util.spec_from_file_location("r112_sol3_coverage_test", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.combine("KNOWN", None, []), (True, "NO_LAYER", 0, 0, 0))


class AssemblyTests(unittest.TestCase):
    def test_shared_key_counts_once_in_union(self):
        found = {"known": 1, "path": "COMPLETE", "events": 2, "cash_failure": 0, "basis_failure": 0}
        cross = list(group_cross({(425, "TEST"): found}, {(425, "TEST"): ["FIRST", "LAST"]}))
        rows = [row for row in cross if row["keys"]]
        self.assertEqual([r["scope"] for r in rows], ["FIRST", "LAST", "UNION"])
        self.assertEqual([r["events"] for r in rows], [2, 2, 2])
        self.assertEqual([r["denominator"] for r in rows], [1, 1, 1])

    def test_source_duplicates_fail_closed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "shared").mkdir()

            def save(name, fields, rows):
                with (root / "shared" / name).open("w", newline="", encoding="utf-8") as file:
                    writer = csv.DictWriter(file, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)

            membership = {(425, "TEST"): ["FIRST"]}
            save("paths.csv", PATH_FIELDS, [path(), path()])
            with self.assertRaisesRegex(ValueError, "paths.csv - повтор"):
                load_holder_layer(root, membership)
            save("paths.csv", PATH_FIELDS, [path()])
            save("events.csv", EVENT_FIELDS, [event(), event()])
            with self.assertRaisesRegex(ValueError, "events.csv - чужой ключ или повтор"):
                load_holder_layer(root, membership)
            save("events.csv", EVENT_FIELDS, [event(), event(date="2007-06-19")])
            _, events = load_holder_layer(root, membership)
            self.assertEqual(len(events[425, "TEST"]), 2)

    def test_duplicate_outcome_is_not_counted_twice_or_replaced(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "outcomes.csv"
            row = {
                "t": "425", "key": "TEST", "end_expected": "2007-06-29", "end": "",
                "available": "", "source": "", "state": "NO_ROW", "value": "",
            }
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=OUTCOME_FIELDS)
                writer.writeheader()
                writer.writerows([row, row])
            with self.assertRaisesRegex(ValueError, "outcomes.csv - повтор"):
                load_outcomes(path, {(425, "TEST"): ["FIRST"]}, {426: date(2007, 6, 29)})

    def test_published_outcome_obeys_strict_time_bounds(self):
        zone = ZoneInfo("America/New_York")
        row = {
            "state": "KNOWN", "source": "observed_saved_snapshot_proxy", "end": "2021-12-31",
            "available": "2021-12-31T22:00:00+00:00", "value": "0",
        }
        end = date(2021, 12, 31)
        self.assertEqual(known_value(row, end, zone), 0.0)
        for stamp in ("2021-12-31T21:00:00+00:00", "2022-01-01T00:00:00+00:00", "2021-12-31T22:00:00"):
            with self.subTest(stamp=stamp):
                with self.assertRaises(ValueError):
                    known_value({**row, "available": stamp}, end, zone)
        with self.assertRaises(ValueError):
            known_value({**row, "value": "nan"}, end, zone)
        with self.assertRaises(ValueError):
            known_value({**row, "end": "2021-12-30"}, end, zone)
        with self.assertRaises(ValueError):
            known_value({**row, "source": "missing_endpoint_quote"}, end, zone)

    def test_unknown_status_keeps_missing_numeric_value(self):
        zone = ZoneInfo("America/New_York")
        row = {"state": "END", "value": ""}
        self.assertIsNone(known_value(row, date(2007, 6, 29), zone))
        with self.assertRaises(ValueError):
            known_value({**row, "value": "0"}, date(2007, 6, 29), zone)


class PairTests(unittest.TestCase):
    def test_hit_equality_and_complete_pair_denominator(self):
        packet = [(key, 0.0) for key in "ABCDE"]
        result = {(425, key): {"path": "INCOMPLETE" if key == "B" else "COMPLETE"} for key in "ABCDE"}
        values = {(425, key): value for key, value in zip("ABCDE", (0.0, -0.3, 0.3, None, -0.1))}
        row = pair_date(425, "FIRST", packet, result, values, "2007-05-31", "2007-06-29")
        self.assertEqual((row["known_joint_events"], row["known_pairs"]), (3, 6))
        self.assertEqual((row["complete_joint_events"], row["complete_pairs"]), (1, 3))

    def test_undefined_strict_rate_is_not_zero(self):
        packet = [("A", 0), ("B", 0)]
        result = {(425, key): {"path": "CENSORED"} for key in "AB"}
        values = {(425, key): 0.1 for key in "AB"}
        row = pair_date(425, "FIRST", packet, result, values, "2007-05-31", "2007-06-29")
        self.assertEqual(row["known_rate"], Fraction(0))
        self.assertIsNone(row["complete_rate"])
        self.assertEqual(row["strict_unavailable_reason"], "RIGHT_BOUNDARY")

    def test_date_selection_pair_selection_and_reweight_are_separate(self):
        def daily(year, known_n, known_d, complete_n, complete_d):
            return {
                "outcome_year": year, "known_joint_events": known_n, "known_pairs": known_d,
                "complete_joint_events": complete_n, "complete_pairs": complete_d, "known_rate": Fraction(known_n, known_d),
                "complete_rate": Fraction(complete_n, complete_d) if complete_d else None,
            }
        rows = [daily(2007, 3, 3, 0, 0), daily(2008, 1, 6, 1, 1), daily(2008, 3, 6, 1, 3)]
        totals = contrasts(pool(rows))
        self.assertEqual((totals["known_rate"], totals["matched_rate"], totals["complete_rate"]),
                         (Fraction(7, 15), Fraction(1, 3), Fraction(1, 2)))
        self.assertEqual(totals["date_delta"], Fraction(-2, 15))
        self.assertEqual(totals["within_date_pair_delta"], Fraction(1, 3))
        self.assertEqual(totals["date_reweight_delta"], Fraction(-1, 6))
        self.assertEqual(totals["total_delta"], Fraction(1, 30))
        years = list(year_rows(rows, "FIRST", totals))
        self.assertIsNone(years[0]["complete_rate"])
        self.assertEqual(sum(row["pooled_total_delta_contribution"] for row in years), Fraction(1, 30))


if __name__ == "__main__":
    unittest.main()
