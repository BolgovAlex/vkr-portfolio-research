import sys
import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import change
from run import COUNT_FIELDS, _interval, _public_example, _window

START = "1991-11-29"
END = "1991-12-31"


def pair(**changes):
    return {
        "start": START, "end": END, "ticker": "ZZ.001", "start_seen": True, "end_status": "SEEN",
        "left": "yahoo", "right": "yahoo", "crossing": False, "factor": 1.25, "sessions": 21,
        "endpoint": 0.125,
    } | changes


class ChangeTests(unittest.TestCase):
    def test_return_is_fractional_and_preserves_input(self):
        source = pair()
        before = deepcopy(source)
        self.assertEqual(change(source), {"value": 0.25, "reason": "OK"})
        self.assertEqual(change(pair(factor=1)), {"value": 0.0, "reason": "OK"})
        self.assertEqual(change(pair(factor=0.75)), {"value": -0.25, "reason": "OK"})
        self.assertEqual(source, before)

    def test_common_gates_take_precedence_in_contract_order(self):
        rows = (
            (pair(factor=None, start_seen=False, end_status="OUTSIDE", crossing=True, left="MISSING"), "START_NO_CLOSE"),
            (pair(factor=None, end_status="OUTSIDE", crossing=True, right="MISSING"), "END_OUTSIDE"),
            (pair(factor=None, end_status="NO_CLOSE", crossing=True, right="INVALID"), "END_NO_CLOSE"),
            (pair(factor=None, crossing=True, left="EXCLUDED"), "EVENT_CROSSING"),
        )
        for row, reason in rows:
            with self.subTest(reason=reason):
                self.assertEqual(change(row), {"value": None, "reason": reason})

    def test_two_price_statuses_are_separate_and_preserve_missing(self):
        for left, right, reason in (
            ("MISSING", "EXCLUDED", "PRICE_LEFT_MISSING_RIGHT_EXCLUDED"),
            ("INVALID", "MISSING", "PRICE_LEFT_INVALID_RIGHT_MISSING"),
            ("wiki", "EXCLUDED", "PRICE_LEFT_OK_RIGHT_EXCLUDED"),
            ("EXCLUDED", "tiingo", "PRICE_LEFT_EXCLUDED_RIGHT_OK"),
        ):
            with self.subTest(left=left, right=right):
                self.assertEqual(change(pair(factor=None, left=left, right=right)), {"value": None, "reason": reason})

    def test_two_valid_but_different_providers_are_never_combined(self):
        self.assertEqual(change(pair(factor=None, left="wiki", right="tiingo")),
                         {"value": None, "reason": "PROVIDER_MISMATCH"})
        with self.assertRaisesRegex(ValueError, "наличие противоречит допуску PROVIDER_MISMATCH"):
            change(pair(left="wiki", right="tiingo"))

    def test_factor_must_agree_with_admission_in_both_directions(self):
        for row in (pair(factor=None), pair(crossing=True), pair(right="EXCLUDED"), pair(end_status="OUTSIDE")):
            with self.subTest(reason=row["end_status"]), self.assertRaisesRegex(ValueError, "наличие противоречит допуску"):
                change(row)

    def test_invalid_factors_do_not_leak_in_error(self):
        for factor in (0, -0.2345678901, float("inf"), float("nan"), True, "1.25", 10 ** 400):
            with self.subTest(factor_type=type(factor).__name__), self.assertRaisesRegex(ValueError,
                                                                                         "^row.factor: требуется положительное конечное число$"):
                change(pair(factor=factor))

    def test_key_and_structure_are_validated(self):
        invalid = (
            ({k: v for k, v in pair().items() if k != "left"}, "отсутствует обязательное поле"),
            (pair(ticker=""), "архивная метка"),
            (pair(start="19911129"), "некорректная дата ISO"),
            (pair(end="1992-01-31"), "смежным месяцам"),
            (pair(start=END, end=START), "смежным месяцам"),
            (pair(start_seen=1), "логический признак"),
            (pair(crossing=None), "логический признак"),
            (pair(end_status="MISSING"), "состояние конечного закрытия"),
            (pair(right="carried"), "неизвестное состояние поставщика"),
        )
        for row, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                change(row)

    def test_can_import_by_arbitrary_file_name(self):
        spec = spec_from_file_location("role_r125_test_alias", Path(__file__).with_name("api.py"))
        if spec is None or spec.loader is None:
            self.fail("Не найден файл api.py")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.change(pair()), change(pair()))


class ReportingTests(unittest.TestCase):
    def test_public_s03_is_independent_and_requires_exact_sessions(self):
        early = pair(factor=None, left="EXCLUDED", right="EXCLUDED")
        self.assertEqual(change(early)["value"], None)
        self.assertEqual(_public_example(early), ("OK", 0.125))
        for days in (19, 20, 22):
            with self.subTest(days=days):
                row = pair(sessions=days)
                self.assertEqual(change(row)["reason"], "OK")
                self.assertEqual(_public_example(row), ("CALENDAR_NOT_21", None))
        self.assertEqual(_public_example(pair(crossing=True)), ("EVENT_CROSSING", None))
        self.assertEqual(_public_example(pair(endpoint=None)), ("MISSING_S03_ENDPOINT", None))

    def test_aggregate_std_and_no_individual_new_values_in_examples(self):
        rows = [
            pair(ticker="AAPL"),
            pair(ticker="ZZ.002", factor=0.9),
            pair(ticker="ZZ.003", factor=None, end_status="NO_CLOSE", right="MISSING"),
            pair(ticker="ZZ.004", factor=None, right="wiki"),
            pair(ticker="ZZ.005", factor=None, left="EXCLUDED", right="INVALID"),
        ]
        examples = {}
        month, reasons = _interval(START, END, rows, examples)
        self.assertEqual(
            (month["rows"], month["known_changes"], month["general_blocked"], month["price_unavailable"],
             month["provider_mismatch"], month["raw_missing_any"], month["missing_after_general"]),
            (5, 2, 1, 1, 1, 1, 0),
        )
        self.assertEqual(month["std_population_pp"], 17.5)
        self.assertEqual(sum(reasons.values()), len(rows))
        for example in examples.values():
            self.assertTrue({"value", "factor", "endpoint"}.isdisjoint(example))
        mixed = examples["FIRST_DIFFERENT_ALLOWED_PROVIDERS"]
        self.assertEqual((mixed["ticker"], mixed["new_series_status"]), ("ZZ.004", "PROVIDER_MISMATCH"))

    def test_single_value_emits_no_monthly_dispersion(self):
        month, _ = _interval(START, END, [pair()], {})
        self.assertEqual(month["known_changes"], 1)
        self.assertIsNone(month["std_population_pp"])

    def test_monthly_conflicting_key_or_dates_stop(self):
        for rows in ([pair(), pair()], [pair(end="1992-01-31")]):
            with self.subTest(row_count=len(rows)), self.assertRaisesRegex(ValueError, "чужую дату или повтор ключа"):
                _interval(START, END, rows, {})

    def test_windows_end_before_signal_and_slide_one_interval(self):
        months = [f"{1990 + index // 12}-{index % 12 + 1:02d}-28" for index in range(63)]
        indexes = {date: idx for idx, date in enumerate(months)}
        counts = dict.fromkeys(COUNT_FIELDS, 0) | {"rows": 1, "known_changes": 1, "general_pass": 1}
        results = [{"start": s, "end": e, **counts} for s, e in zip(months, months[1:])]
        first = _window(results[:60], months[61], months, indexes)
        second = _window(results[1:61], months[62], months, indexes)
        self.assertEqual((first["months"], first["first_start"], first["last_end"]), (60, months[0], months[60]))
        self.assertEqual((second["months"], second["first_start"], second["last_end"]), (60, months[1], months[61]))
        wrong = results[:59] + [results[59] | {"end": months[61]}]
        with self.assertRaisesRegex(ValueError, "за разрешенной границей"):
            _window(wrong, months[61], months, indexes)


if __name__ == "__main__":
    unittest.main()
