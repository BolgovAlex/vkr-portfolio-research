import unittest
from copy import deepcopy
from pathlib import Path

from api import FIELDS, roster
from run import FIRST_SIGNAL, LAST_SIGNAL, analyze, load_module


def row(day, ticker, observed=True, missing=()):
    return {
        "day": day,
        "ticker": ticker,
        "observed": observed,
        "values": {field: None if field in missing else 0 for field in FIELDS},
    }


class RosterTest(unittest.TestCase):
    def setUp(self):
        self.before = [row("1996-11-29", "ZZ")]
        self.after = [row("1996-12-31", "ZZ")]

    def test_exact_keys_and_separate_quality_flags(self):
        previous = [
            row("1996-11-29", "ZZ-199612", observed=False, missing=FIELDS),
            self.before[0],
        ]
        current = [
            row("1996-12-31", "ZZ-202211", observed=False, missing=FIELDS),
            row("1996-12-31", "XX", missing=(FIELDS[0],)),
            row("1996-12-31", "AA", observed=False),
            self.after[0],
        ]
        current[-1]["values"]["drawdown_252"] = -0.5
        self.assertEqual(roster(previous, current), {
            "day": "1996-12-31",
            "members": ["AA", "XX", "ZZ", "ZZ-202211"],
            "entered": ["AA", "XX", "ZZ-202211"],
            "exited": ["ZZ-199612"],
            "retained": ["ZZ"],
            "no_close": ["AA", "ZZ-202211"],
            "incomplete": ["XX", "ZZ-202211"],
        })

    def test_shuffled_augmented_rows_keep_original_data(self):
        previous = [*self.before, row("1996-11-29", "AA")]
        current = [*self.after, row("1996-12-31", "BB", missing=(FIELDS[0],))]
        augmented = [
            {**record, "sources": {field: "base" for field in FIELDS}}
            for record in reversed(current)
        ]
        originals = deepcopy((previous, augmented))
        self.assertEqual(roster(previous[::-1], augmented), roster(previous, current))
        self.assertEqual((previous, augmented), originals)

    def test_return_is_new_entry(self):
        earlier = [*self.before, row("1996-11-29", "XX")]
        later = [
            row("1997-01-31", "ZZ"),
            row("1997-01-31", "XX", observed=False, missing=FIELDS),
        ]
        self.assertEqual(roster(earlier, self.after)["exited"], ["XX"])
        returned = roster(self.after, later)
        self.assertEqual(returned["entered"], ["XX"])
        self.assertEqual(returned["retained"], ["ZZ"])
        self.assertEqual(returned["incomplete"], ["XX"])

    def test_rejects_repeated_keys_in_either_slice(self):
        for before, after in (
            (self.before + deepcopy(self.before), self.after),
            (self.before, self.after + deepcopy(self.after)),
        ):
            with self.subTest(before=len(before), after=len(after)):
                with self.assertRaisesRegex(ValueError, "повтор"):
                    roster(before, after)

    def test_rejects_two_dates_in_a_slice(self):
        for before, after in (
            (self.before + [row("1996-11-28", "AA")], self.after),
            (self.before, self.after + [row("1996-12-30", "AA")]),
        ):
            with self.subTest(before=len(before), after=len(after)):
                with self.assertRaisesRegex(ValueError, "разные даты"):
                    roster(before, after)

    def test_one_month_forward_including_year_boundary(self):
        self.assertEqual(
            roster(self.after, [row("1997-01-31", "ZZ")])["retained"], ["ZZ"],
        )
        for day in ("1996-10-31", "1996-11-30", "1997-01-31"):
            with self.subTest(day=day):
                with self.assertRaisesRegex(ValueError, "соседними месяцами"):
                    roster(self.before, [row(day, "ZZ")])

    def test_rejects_noncanonical_iso_dates(self):
        for day in ("19961231", "1996-12-31T00:00:00", "1996-12-32", None):
            with self.subTest(day=day):
                with self.assertRaisesRegex(ValueError, "дата ISO|дата YYYY-MM-DD"):
                    roster(self.before, [row(day, "ZZ")])

    def test_rejects_missing_required_structure(self):
        broken_fields = deepcopy(self.after[0])
        del broken_fields["values"][FIELDS[0]]
        for damaged, message in (
            ([], "непустой список"),
            ([None], "строка должна быть словарем"),
            ([{**self.after[0], "observed": 0}], "логическое observed"),
            ([{**self.after[0], "ticker": " "}], "непустой ticker"),
            ([{**self.after[0], "values": None}], "11 ключей"),
            ([broken_fields], "11 ключей"),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    roster(self.before, damaged)

    def test_rejects_nonfinite_or_nonnumeric_values(self):
        for value in (True, "0", float("nan"), float("inf")):
            with self.subTest(value=value):
                changed = deepcopy(self.after)
                changed[0]["values"][FIELDS[0]] = value
                with self.assertRaisesRegex(ValueError, "конечного числа"):
                    roster(self.before, changed)

    def test_import_with_arbitrary_module_name(self):
        api = load_module("r124_integration_name", Path(__file__).with_name("api.py"))
        self.assertEqual(api.roster(self.before, self.after), roster(self.before, self.after))


class RealPanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tape = load_module("r124_test_tape", Path(__file__).resolve().parents[2] / "tape.py")
        cls.date_requests = []
        cls.read_days = []
        cls.roster_calls = []

        class GuardedTape:
            FIELDS = tape.FIELDS

            @staticmethod
            def dates(asof):
                cls.date_requests.append(asof)
                return tape.dates(asof)

            @staticmethod
            def months(days):
                if any(day > LAST_SIGNAL for day in days):
                    raise AssertionError("Запрошен блок за последней датой R124")
                for frame in tape.months(days):
                    cls.read_days.append(frame[0])
                    yield frame

        def check_prefix(previous, current):
            cls.roster_calls.append((previous[0]["day"], current[0]["day"], tuple(cls.read_days[-2:])))
            return roster(previous, current)

        cls.summary, cls.transitions, cls.queue, cls.incomplete, cls.returned = analyze(
            GuardedTape(), check_prefix,
        )

    def test_observed_transitions_and_full_counts(self):
        self.assertEqual(len(self.transitions), 300)
        self.assertEqual(len(self.queue), 1295)
        self.assertEqual(self.summary["totals"], {
            "entered": 650,
            "exited": 645,
            "entered_incomplete": 210,
            "entered_no_close": 0,
            "unique_entered_tickers": 636,
            "unique_incomplete_entered_tickers": 210,
        })
        balance = 500
        for counts in self.transitions:
            balance += counts["entered"] - counts["exited"]
            self.assertEqual(counts["members"], balance)
            self.assertEqual(counts["members"], counts["retained"] + counts["entered"])
        self.assertEqual(self.summary["submission"], "STOP")
        self.assertEqual(self.summary["historical_availability"], "UNKNOWN")

    def test_first_transition_preserves_all_six_changes(self):
        first = self.summary["first_transition"]
        self.assertEqual((first["previous_day"], first["day"]), ("1996-11-29", FIRST_SIGNAL))
        self.assertEqual(first["exited_tickers"], ["BLY-199612", "CNW-201510", "TEN-199612"])
        self.assertEqual(first["entered_tickers"], ["GDT-200604", "MBI", "TEN-202211"])
        self.assertEqual(first["retained"], 497)
        initial_queue = {record["ticker"]: record for record in self.queue if record["day"] == FIRST_SIGNAL}
        self.assertEqual(len(initial_queue), 6)
        for ticker, action, day in (
            ("TEN-199612", "EXIT", "1996-11-29"),
            ("CNW-201510", "EXIT", "1996-11-29"),
            ("TEN-202211", "ENTER", FIRST_SIGNAL),
        ):
            with self.subTest(ticker=ticker):
                self.assertEqual(initial_queue[ticker]["action"], action)
                self.assertEqual(initial_queue[ticker]["fields_day"], day)
        self.assertEqual(initial_queue["TEN-202211"]["known_fields"], 0)
        self.assertEqual(initial_queue["CNW-201510"]["known_fields"], 0)

    def test_exact_label_history_with_no_position_or_field_fill(self):
        incomplete = self.summary["first_incomplete_entry"]
        self.assertEqual(incomplete["ticker"], "GDT-200604")
        self.assertEqual(incomplete["first_complete_day"], "UNKNOWN")
        self.assertEqual(len(self.incomplete), 112)
        self.assertEqual(incomplete["known_fields_range"], [8, 8])
        self.assertEqual(
            incomplete["always_missing_fields"],
            ["relative_volume_20", "parkinson_21_annualized", "atr_14_pct"],
        )
        self.assertEqual(self.incomplete[-1]["day"], "2006-03-31")

        self.assertEqual(self.summary["first_return_after_recorded_exit"], {
            "ticker": "MEE-201106",
            "last_present_day": "2000-11-30",
            "exit_day": "2000-12-29",
            "return_day": "2008-06-30",
            "position": "UNKNOWN",
            "absent_months": 90,
        })
        self.assertEqual(
            [record["membership"] for record in self.returned],
            ["PRESENT", "EXITED"] + ["ABSENT"] * 89 + ["RETURNED"],
        )
        self.assertEqual({record["position"] for record in self.returned}, {"UNKNOWN"})

    def test_only_the_available_pair_is_read_before_each_report(self):
        self.assertEqual(self.date_requests, [LAST_SIGNAL])
        self.assertEqual(len(self.read_days), 301)
        self.assertEqual(self.read_days[:2], ["1996-11-29", FIRST_SIGNAL])
        self.assertEqual(self.read_days[-1], LAST_SIGNAL)
        self.assertEqual(len(self.roster_calls), 300)
        self.assertTrue(all((previous, day) == opened for previous, day, opened in self.roster_calls))


if __name__ == "__main__":
    unittest.main()
