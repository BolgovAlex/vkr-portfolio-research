import csv
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from api import inventory
from run import BASE, TABLES, calculate, load_tape, verify_inputs, write_result
from study import analyze


ROOT = Path(__file__).resolve().parents[5]
DAYS = ("2019-12-31", "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07")


def _calendar(*days):
    return [dict(year="2020", model="H", date=day) for day in days]


def _fill(day, issue, qty, **overrides):
    return dict(year="2020", model="H", date=day, issue=issue, qty=str(qty)) | overrides


def _action(day, issue, split="1"):
    return dict(date=day, issue=issue, split=split, unit_status="")


class InventoryTests(unittest.TestCase):
    def test_incoming_quantity_precedes_split_and_sale(self):
        _, start, split_day, next_day, _ = DAYS
        cal = _calendar(*DAYS[:4])
        fills = [_fill(start, "A", 4), _fill(split_day, "A", -5)]
        actions = [_action(split_day, "A", "3/2"), _action(next_day, "A")]
        before = deepcopy((cal, fills, actions))
        history = inventory(cal, fills, actions)
        self.assertEqual((history[2]["prior"], history[2]["positions"]), ({"A": 4}, {"A": 1}))
        self.assertEqual((history[3]["prior"], history[3]["positions"]), ({"A": 1}, {"A": 1}))
        self.assertEqual((cal, fills, actions), before)

    def test_full_exit_preserves_incoming_quantity_and_allows_later_entry(self):
        _, start, sold, waiting, reentry = DAYS
        result = inventory(
            _calendar(*DAYS), [_fill(start, "A", 5), _fill(sold, "A", -5), _fill(reentry, "A", 3)],
            [_action(sold, "A")],
        )
        self.assertEqual((result[2]["prior"], result[2]["positions"]), ({"A": 5}, {}))
        self.assertEqual((result[3]["prior"], result[3]["positions"]), ({}, {}))
        self.assertEqual((result[4]["prior"], result[4]["positions"]), ({}, {"A": 3}))
        self.assertEqual(result[4]["blockers"], {})

    def test_unknown_split_does_not_spread_or_clear_at_a_sale(self):
        _, buy, split, quoted, _ = DAYS
        result = inventory(
            _calendar(*DAYS[:4]), [_fill(buy, "A", 5), _fill(buy, "B", 7), _fill(split, "A", -5),
                                  _fill(split, "B", 2), _fill(quoted, "A", 4)],
            [_action(split, "A", "UNKNOWN"), _action(split, "B"), _action(quoted, "A"), _action(quoted, "B")],
        )
        self.assertEqual(result[2]["prior"], {"A": 5, "B": 7})
        self.assertEqual(result[2]["positions"], {"A": None, "B": 9})
        self.assertEqual(result[3]["positions"], {"A": None, "B": 9})
        self.assertEqual(result[3]["blockers"], {"A": "UNKNOWN_SPLIT"})

    def test_disappearance_of_coverage_is_local_and_persistent(self):
        _, buy, missing, covered_again, _ = DAYS
        result = inventory(
            _calendar(*DAYS[:4]), [_fill(buy, "A", 3), _fill(buy, "B", 4), _fill(covered_again, "A", -3)],
            [_action(missing, "B"), _action(covered_again, "A"), _action(covered_again, "B")],
        )
        self.assertEqual(result[1]["positions"], {"A": 3, "B": 4})
        self.assertEqual(result[2]["positions"], {"A": None, "B": 4})
        self.assertEqual(result[3]["positions"], {"A": None, "B": 4})
        self.assertEqual(result[3]["blockers"], {"A": "NO_ACTION_COVERAGE"})

    def test_fractional_result_and_insufficient_shares_are_local(self):
        _, buy, changed, _, _ = DAYS
        result = inventory(
            _calendar(*DAYS[:3]), [_fill(buy, "A", 1), _fill(buy, "B", 3), _fill(buy, "C", 4),
                                  _fill(changed, "B", -7)],
            [_action(changed, "A", "1/2"), _action(changed, "B", "2"), _action(changed, "C")],
        )
        self.assertEqual(result[-1]["positions"], {"A": None, "B": None, "C": 4})
        self.assertEqual(result[-1]["blockers"], {"A": "FRACTIONAL_POSITION", "B": "INSUFFICIENT_SHARES"})

    def test_zero_before_first_purchase_needs_no_previous_unit(self):
        _, buy, _, _, _ = DAYS
        rows = inventory(_calendar(*DAYS[:2]), [_fill(buy, "Z", 9)], [_action(buy, "Z", "UNKNOWN")])
        self.assertEqual((rows[1]["prior"], rows[1]["positions"], rows[1]["blockers"]), ({}, {"Z": 9}, {}))

    def test_duplicate_keys_foreign_books_and_outside_slice_are_rejected(self):
        opening, later, future, _, _ = DAYS
        cal = _calendar(opening, later)
        good = _fill(later, "A", 2)
        for days, fills, actions in (
            (cal + [cal[0]], [], []), (cal, [good, good], []),
            (_calendar("2021-01-04"), [], []),
            (cal, [], [_action(later, "A"), _action(later, "A")]),
            (cal, [good | {"model": "M"}], []), (cal, [_fill(future, "A", 1)], []),
            (cal, [], [_action(future, "A")]),
        ):
            with self.subTest(days=days, fills=fills, actions=actions), self.assertRaises(ValueError):
                inventory(days, fills, actions)

    def test_invalid_fractions_zero_fills_and_shapes_are_rejected(self):
        opening, later, _, _, _ = DAYS
        cal = _calendar(opening, later)
        for fills, actions in (
            ([_fill(later, "A", 0)], []), ([_fill(later, "A", "1/2")], []),
            ([], [_action(later, "A", "0")]), ([], [_action(later, "A", "-2")]),
            ([], [_action(later, "A", 1.5)]), ([], [{"date": later, "issue": "A"}]),
        ):
            with self.subTest(fills=fills, actions=actions), self.assertRaises(ValueError):
                inventory(cal, fills, actions)

    def test_signal_mismatch_is_reported_without_rebasing_quantity(self):
        opening, buy, intermediate, _, _ = DAYS
        book = ("2020", "H")
        same = _action(intermediate, "A")
        history = inventory(_calendar(opening, buy, intermediate), [_fill(buy, "A", 1)], [same])
        controls = {(*book, opening): 0, (*book, buy): 1, (*book, intermediate): 1}
        signals = {(*book, opening): {}, (*book, buy): {"A": 2}}
        tables, receipt = analyze({book: history}, {(*book, buy): {"A": 1}},
                                  {intermediate: {"A": same}}, signals, controls)
        self.assertEqual(tables[0][-1]["count_status"], "MATCH")
        self.assertEqual(history[-1]["prior"], {"A": 1})
        first = receipt["first_signal_mismatch"]
        self.assertEqual((first["date"], first["issue"], first["closing"], first["observed"]), (buy, "A", 1, 2))


class PublishedDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculate(ROOT)

    def test_all_nine_books_and_all_existing_controls(self):
        daily, _, signals, _, _, blocked, action_checks = self.tables
        self.assertEqual((len(self.receipt["books"]), self.receipt["recorded_fills"]), (9, 1387))
        self.assertEqual((len(daily), self.receipt["matched_daily_counts"]), (2280, 2280))
        self.assertEqual((len(signals), self.receipt["matched_signals"], self.receipt["matched_signal_lots"]),
                         (108, 108, 1010))
        self.assertEqual((len(blocked), len(action_checks)), (0, 5))
        self.assertTrue(all(r["split"] == "UNKNOWN" and r["positive_prior_books"] == 0 for r in action_checks))

    def test_calendar_boundary_between_two_h_starts_uses_two_books(self):
        daily = {(r["year"], r["model"], r["date"]): r for r in self.tables[0]}
        self.assertEqual(daily["2019", "H", "2019-12-31"]["position_count"], 11)
        self.assertEqual(daily["2020", "H", "2019-12-31"]["position_count"], 0)
        self.assertEqual(daily["2020", "H", "2020-12-31"]["position_count"], 12)
        self.assertEqual(daily["2021", "H", "2020-12-31"]["position_count"], 0)

    def test_named_series_leave_and_reenter_in_recorded_quantities(self):
        rows = {(r["year"], r["date"], r["issue"]): r for r in self.tables[4]}
        expected = {
            ("2019", "2019-01-02", "81"): (0, 344, 344),
            ("2019", "2019-04-01", "81"): (341, -341, 0),
            ("2021", "2021-01-04", "95"): (0, 30, 30),
            ("2021", "2021-08-02", "95"): (45, -45, 0),
            ("2021", "2021-11-01", "95"): (0, 46, 46),
            ("2021", "2021-12-01", "95"): (46, -1, 45),
        }
        for key, values in expected.items():
            row = rows[key]
            self.assertEqual((row["prior"], row["recorded_fill_qty"], row["closing"]), values)

    def test_largest_position_and_error_of_stale_signal_composition(self):
        cases = self.receipt["examples"]
        large = cases["largest_position"]
        self.assertEqual((large["year"], large["model"], large["date"], large["issue"]), ("2020", "H", "2020-11-02", "3"))
        self.assertEqual((large["closing"], large["stale_position"], large["difference"]), (417, 166, 251))
        self.assertEqual(cases["largest_stale_error"]["score"], 394)

    def test_actual_signal_and_between_signal_physical_prefixes(self):
        calendar, fills, actions = load_tape(ROOT / BASE / "shared")
        book = ("2020", "H")
        for cutoff, prior, closing in (("2020-10-30", 166, 166), ("2020-11-02", 166, 417)):
            days = [row for row in calendar[book] if row["date"] <= cutoff]
            deals = [row for row in fills[book] if row["date"] <= cutoff]
            relevant = [row for day in days for row in actions.get(day["date"], {}).values()]
            state = inventory(days, deals, relevant)[-1]
            self.assertEqual((state["date"], state["prior"]["3"], state["positions"]["3"]), (cutoff, prior, closing))
            stored = next(r for r in self.tables[1] if (r["year"], r["model"], r["date"], r["issue"])
                          == (*book, cutoff, "3"))
            self.assertEqual((state["prior"]["3"], state["positions"]["3"]), (stored["prior"], stored["closing"]))

    def test_manifest_and_output_artifacts(self):
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            (temp / BASE).mkdir(parents=True)
            (temp / BASE / "sol_1.sha256").write_text("different manifest\n")
            with self.assertRaisesRegex(ValueError, "STOP: опись"):
                verify_inputs(temp)
            out = temp / "output"
            write_result(ROOT, out)
            self.assertEqual({p.name for p in out.iterdir()}, {*(name + ".csv" for name in TABLES),
                                                              "section.md", "summary.json"})
            with (out / "blockers.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(list(csv.DictReader(file)), [])
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["limits"]["real_broker_positions"], "UNKNOWN")
            self.assertEqual(summary["limits"]["new_market_run"], "STOP")


if __name__ == "__main__":
    unittest.main()
