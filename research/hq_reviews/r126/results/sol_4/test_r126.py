import sys
import unittest
from collections import Counter
from copy import deepcopy
from datetime import date, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import HISTORY, SOURCES, changes
from run import _cohort, _compare_month

START = "2020-02-28"
END = "2020-03-31"
LAST = date.fromisoformat(END)
DAYS = [
    (LAST - timedelta(days=i)).isoformat() for i in reversed(range(400))
    if (LAST - timedelta(days=i)).weekday() < 5
]
FIRST = DAYS[-HISTORY]
OFFSET = DAYS[-HISTORY:].index(START)


def frame(day, ticker="ZZ.001", observed=True, ident: str | None = "id-1"):
    return {
        "day": day,
        "base": [{"day": day, "ticker": ticker, "observed": observed}],
        "extra": [{"day": day, "ticker": ticker, "id": ident}] if ident is not None else [],
        "prices": [],
        "events": [],
    }


def window(source="kibot", start_price=200, end_price=225, **fields):
    bars = [[10, 10] for _ in range(HISTORY)]
    bars[OFFSET] = [50, start_price]
    bars[-1] = [150, end_price]
    return {
        "ticker": "ZZ.001", "source": source, "permno": "id-1", "first_session": FIRST,
        "bars": bars, "agrees": True, "count": HISTORY,
    } | fields


def answer(value, reason="OK"):
    return {"value": value, "reason": reason}


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self.previous = frame(START)
        self.current = frame(END)

    def test_exact_slice_adjusted_prices_and_independent_versions(self):
        a = window()
        a["bars"][OFFSET - 1] = None
        self.current["prices"] = [window("yahoo", start_price=200, end_price=200), a]
        self.previous["prices"] = ["Не используется"]
        before = deepcopy((self.previous, self.current, DAYS))
        out = changes(self.previous, self.current, DAYS)
        self.assertEqual(out, {"ZZ.001": {"kibot": answer(0.125), "yahoo": answer(0.0)}})
        self.assertEqual((self.previous, self.current, DAYS), before)

    def test_both_observed_and_same_literal_ticker_are_required(self):
        for previous, current, reason in (
            (frame(START, observed=False), self.current, "START_NO_CLOSE"),
            (self.previous, frame(END, observed=False), "END_NO_CLOSE"),
            (self.previous, frame(END, ticker="ZZ.001-OLD"), "END_OUTSIDE"),
        ):
            with self.subTest(reason=reason):
                result = changes(previous, current, DAYS)["ZZ.001"]
                self.assertEqual(result, dict.fromkeys(SOURCES, answer(None, reason)))

    def test_events_on_s_interior_and_e_each_block(self):
        for day in (START, "2020-03-10", END):
            with self.subTest(day=day):
                previous, current = frame(START), frame(END)
                target = previous if day == START else current
                target["events"].append({"day": day, "ticker": "ZZ.001"})
                current["prices"].append(window())
                actual = changes(previous, current, DAYS)["ZZ.001"]
                self.assertEqual(actual, dict.fromkeys(SOURCES, answer(None, "EVENT_CROSSING")))
        self.previous["events"] = [{"day": "2020-02-20", "ticker": "ZZ.001"}]
        self.current["prices"] = [window()]
        self.assertEqual(changes(self.previous, self.current, DAYS)["ZZ.001"]["kibot"], answer(0.125))

    def test_end_identity_required_and_start_identity_only_vetoes(self):
        no_start = frame(START, ident=None)
        self.current["prices"] = [window()]
        identified = self.current["extra"][0]
        self.current["extra"] = [identified | {"source": source} for source in ("early", "verified")]
        self.assertEqual(changes(no_start, self.current, DAYS)["ZZ.001"]["kibot"], answer(0.125))
        bad_start = frame(START, ident="id-2")
        for previous, end, reason in (
            (bad_start, self.current, "CONFLICTING_START_PERMNO"),
            (self.previous, frame(END, ident=None), "NO_END_PERMNO"),
            (self.previous, frame(END), "AMBIGUOUS_END_PERMNO"),
        ):
            if reason == "AMBIGUOUS_END_PERMNO":
                end["extra"] += frame(END, ident="id-2")["extra"]
            with self.subTest(reason=reason):
                result = changes(previous, end, DAYS)["ZZ.001"]
                self.assertEqual(result, dict.fromkeys(SOURCES, answer(None, reason)))
        self.current["prices"] = [window(permno="id-2")]
        self.assertEqual(changes(self.previous, self.current, DAYS)["ZZ.001"]["kibot"],
                         answer(None, "WINDOW_PERMNO_MISMATCH"))

    def test_shared_permno_blocks_both_versions_on_either_edge(self):
        for side in ("start", "end"):
            with self.subTest(side=side):
                previous, current = frame(START), frame(END)
                end_id = "id-1" if side == "end" else "id-2"
                for book, other in (
                    (previous, frame(START, "ZZ.002", ident="id-1" if side == "start" else None)),
                    (current, frame(END, "ZZ.002", ident=end_id)),
                    (previous, frame(START, "ZZ.003", ident=None)),
                    (current, frame(END, "ZZ.003", ident="id-3")),
                ):
                    book["base"].extend(other["base"])
                    book["extra"].extend(other["extra"])
                current["prices"] = [
                    window(source, ticker=ticker, permno=ident)
                    for ticker, ident in (("ZZ.001", "id-1"), ("ZZ.002", end_id), ("ZZ.003", "id-3"))
                    for source in SOURCES
                ]
                actual = changes(previous, current, DAYS)
                for ticker in ("ZZ.001", "ZZ.002"):
                    self.assertEqual(actual[ticker], dict.fromkeys(SOURCES, answer(None, "SHARED_ID")))
                self.assertEqual(actual["ZZ.003"], dict.fromkeys(SOURCES, answer(0.125)))

    def test_shared_end_permno_counts_new_index_member(self):
        added = frame(END, "ZZ.002")
        self.current["base"].extend(added["base"])
        self.current["extra"].extend(added["extra"])
        self.current["prices"] = [window()]
        actual = changes(self.previous, self.current, DAYS)
        self.assertEqual(actual, {"ZZ.001": dict.fromkeys(SOURCES, answer(None, "SHARED_ID"))})

    def test_multiple_candidates_block_only_that_version(self):
        self.current["prices"] = [window(), window(agrees=False), window("yahoo", end_price=175)]
        actual = changes(self.previous, self.current, DAYS)["ZZ.001"]
        self.assertEqual(actual, {"kibot": answer(None, "MULTIPLE_CANDIDATES"), "yahoo": answer(-0.125)})

    def test_full_count_agreement_and_all_price_pairs_on_interval(self):
        missing, invalid_close, invalid_adjusted = window(), window(), window()
        missing["bars"][OFFSET + 1] = None
        invalid_close["bars"][OFFSET + 1][0] = 0
        invalid_adjusted["bars"][OFFSET + 1][1] = float("nan")
        for candidate, reason in (
            (window(count=252), "INCOMPLETE_253"),
            (window(agrees=False), "NO_S03_AGREEMENT"),
            (window(agrees=None), "NO_S03_AGREEMENT"),
            (missing, "MISSING_INTERVAL_PRICE"),
            (invalid_close, "INVALID_INTERVAL_PRICE"),
            (invalid_adjusted, "INVALID_INTERVAL_PRICE"),
        ):
            with self.subTest(reason=reason):
                self.current["prices"] = [candidate]
                result = changes(self.previous, self.current, DAYS)["ZZ.001"]
                self.assertEqual(result, {"kibot": answer(None, reason), "yahoo": answer(None, "NO_SOURCE_WINDOW")})

    def test_bad_calendar_or_structure_raise_clear_errors(self):
        cases = (
            (self.previous, self.current, DAYS + ["2020-04-01"], "календарный префикс"),
            (self.previous, self.current, DAYS[-252:], "календарный префикс"),
            (self.previous, self.current, DAYS[:-1] + DAYS[-2:], "повтор или нарушен порядок"),
            (frame("2020-02-27"), self.current, DAYS, "не является последней сессией"),
            (self.previous, self.current | {"prices": [window(first_session=DAYS[-252])]}, DAYS, "не выровнено"),
            (self.previous, self.current | {"prices": [window(ticker="ZZ.002")]}, DAYS, "чужой ключ"),
            (self.previous, self.current | {"prices": [window(bars=[])]}, DAYS, "253 позиции"),
            (self.previous, self.current | {"events": [{"day": "2020-04-01", "ticker": "ZZ.001"}]}, DAYS, "позже даты"),
            (self.previous, self.current | {"base": self.current["base"] * 2}, DAYS, "повтор ключа"),
        )
        for previous, current, calendar, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                changes(previous, current, calendar)

    def test_import_by_file_with_arbitrary_name(self):
        spec = spec_from_file_location("role_r126_test_alias", Path(__file__).with_name("api.py"))
        if spec is None or spec.loader is None:
            self.fail("Не найден файл api.py")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.changes(self.previous, self.current, DAYS), changes(self.previous, self.current, DAYS))


class AggregationTests(unittest.TestCase):
    def test_unique_gain_and_signs_do_not_combine_versions(self):
        missing = answer(None, "UNKNOWN")
        prior = {
            "OLD": {"s03": answer(0.25), "yahoo_long": missing, "fnspid": missing},
            "NEW": {"s03": missing, "yahoo_long": missing, "fnspid": missing},
            "EMPTY": {"s03": missing, "yahoo_long": missing, "fnspid": missing},
        }
        added = {
            "OLD": {"kibot": answer(-0.25), "yahoo": answer(0.0)},
            "NEW": {"kibot": answer(0.125), "yahoo": answer(0.25)},
            "EMPTY": {"kibot": missing, "yahoo": missing},
        }
        signs, reasons = Counter(), Counter()
        recap = _compare_month(prior, added, signs, reasons)
        self.assertEqual((recap["unique_new"], recap["already_known"], recap["r126_any"], recap["r126_both"]), (1, 1, 2, 2))
        self.assertEqual((recap["after_any"], recap["still_unknown"]), (2, 1))
        self.assertEqual(signs["s03", "kibot", "opposite_sign"], 1)
        self.assertEqual(signs["s03", "yahoo", "one_zero"], 1)
        self.assertEqual(signs["kibot", "yahoo", "same_sign"], 1)
        self.assertEqual(reasons["WITHOUT_ANY_ANSWER", "kibot", "UNKNOWN"], 1)

    def test_cohort_only_counts_old_calendar_gaps_after_evaluation(self):
        edge = "1991-12-31", "1992-01-31"
        periods = {edge: ["session"] * 23}
        missing = answer(None, "UNKNOWN")
        calendar_gap = {"s03": answer(None, "NOT_21_SESSIONS"), "yahoo_long": missing, "fnspid": missing}
        prior = {edge: {"ONE": calendar_gap, "TWO": calendar_gap | {"fnspid": answer(0.125)}}}
        incoming = {edge: {"ONE": {"kibot": answer(0.125), "yahoo": missing}, "TWO": {"kibot": missing, "yahoo": missing}}}
        result, months = _cohort({"ONE", "TWO", "OUTSIDE"}, periods, prior, incoming)
        self.assertEqual((result["members"], result["calendar_gaps"], result["recovered"], result["remaining"]), (1, 1, 1, 0))
        self.assertEqual(months[0]["kibot"], 1)


if __name__ == "__main__":
    unittest.main()
