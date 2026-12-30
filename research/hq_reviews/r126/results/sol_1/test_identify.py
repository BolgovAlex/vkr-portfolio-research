import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import identify, lookup
from run import History, _coverage


DAY = "2020-01-31"
NEXT = "2020-02-28"
LATER = "2020-03-31"


def snapshot(day=DAY, members=("AA",), extra=(), funds=()):
    return {
        "day": day,
        "base": [{"day": day, "ticker": label, "observed": False, "values": {}} for label in members],
        "extra": [
            {"day": day, "ticker": label, "id": identifier, "source": source, "ok253": False}
            for label, identifier, source in extra
        ],
        "funds": [
            {"ticker": label, "security_id": identifier, "provider_ticker": alias,
             "first_session": "2019-01-02", "count": 0}
            for label, identifier, alias in funds
        ],
    }


class IdentifyTest(unittest.TestCase):
    def test_exact_candidates_and_original_strings(self):
        frame = snapshot(
            members=("ZZ", "AA"),
            extra=(("AA", "00081", "early"), ("AA", "00081", "verified")),
            funds=(("AA", "CUSIP.0000AA", "A-OLD"),),
        )
        original = deepcopy(frame)
        self.assertEqual(identify(frame), {
            "AA": {
                "permno": "00081", "cusip": "CUSIP.0000AA", "status": "OK",
                "reason": "PERMNO:UNIQUE|CUSIP:UNIQUE",
            },
            "ZZ": {
                "permno": None, "cusip": None, "status": "UNKNOWN",
                "reason": "PERMNO:NO_SOURCE|CUSIP:NO_SOURCE",
            },
        })
        self.assertEqual(frame, original)

    def test_no_alias_or_cross_namespace_lookup(self):
        result = identify(snapshot(
            members=("AA", "BB"),
            extra=(("BB", "00081", "early"),),
            funds=(("BB", "CUSIP.0000BB", "AA"),),
        ))
        self.assertEqual(result["AA"]["status"], "UNKNOWN")
        self.assertEqual(lookup(result, "permno", "00081"), "BB")
        self.assertEqual(lookup(result, "cusip", "CUSIP.0000BB"), "BB")
        self.assertIsNone(lookup(result, "cusip", "00081"))
        self.assertIsNone(lookup(result, "permno", "81"))
        with self.assertRaisesRegex(ValueError, "пространстве"):
            lookup(result, "ticker", "BB")

    def test_conflict_in_one_source_keeps_independent_candidate(self):
        result = identify(snapshot(
            extra=(("AA", "00081", "early"), ("AA", "00082", "verified")),
            funds=(("AA", "CUSIP.0000AA", "AA"),),
        ))
        self.assertEqual(result["AA"], {
            "permno": None, "cusip": "CUSIP.0000AA", "status": "OK",
            "reason": "PERMNO:AMBIGUOUS|CUSIP:UNIQUE",
        })
        self.assertIsNone(lookup(result, "permno", "00081"))

    def test_shared_id_accounts_for_ambiguous_other_label(self):
        result = identify(snapshot(
            members=("AA", "BB"),
            extra=(("AA", "00101", "early"), ("BB", "00101", "verified"), ("BB", "00102", "yahoo")),
        ))
        self.assertEqual(result["AA"]["reason"], "PERMNO:SHARED_ID|CUSIP:NO_SOURCE")
        self.assertEqual(result["BB"]["reason"], "PERMNO:AMBIGUOUS+SHARED_ID|CUSIP:NO_SOURCE")
        self.assertTrue(all(row["status"] == "UNKNOWN" for row in result.values()))
        self.assertIsNone(lookup(result, "permno", "00102"))

    def test_fund_id_collision_with_nonmember_blocks_match(self):
        result = identify(snapshot(funds=(
            ("AA", "CUSIP.0000AA", "AA"), ("OUTSIDE", "CUSIP.0000AA", "OUT"),
        )))
        self.assertEqual(list(result), ["AA"])
        self.assertIsNone(result["AA"]["cusip"])
        self.assertEqual(result["AA"]["reason"], "PERMNO:NO_SOURCE|CUSIP:SHARED_ID")

    def test_funds_require_one_literal_row_even_for_identical_keys(self):
        for other in ("CUSIP.0000AA", "CUSIP.0000ZZ"):
            with self.subTest(other=other):
                result = identify(snapshot(funds=(
                    ("AA", "CUSIP.0000AA", "AA"), ("AA", other, "ALT"),
                )))
                self.assertIsNone(result["AA"]["cusip"])
                self.assertEqual(result["AA"]["reason"], "PERMNO:NO_SOURCE|CUSIP:AMBIGUOUS")

    def test_malformed_structures_fail_explicitly(self):
        for frame, expected in (
            (snapshot(members=("AA", "AA")), "повтор"),
            (snapshot(members=("",)), "недопустимая архивная метка"),
            (snapshot(extra=(("AA", 81, "early"),)), "недопустимый ключ"),
            ({**snapshot(), "funds": None}, "список строк"),
            ({**snapshot(), "day": "20200131"}, "дата YYYY-MM-DD"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(ValueError, expected):
                    identify(frame)

    def test_mixed_and_future_rows_rejected(self):
        frame = snapshot(extra=(("AA", "81", "early"),), funds=(("AA", "CUSIP.001", "AA"),))
        for field in ("base", "extra", "funds"):
            with self.subTest(field=field):
                changed = deepcopy(frame)
                changed[field][0]["day"] = NEXT
                with self.assertRaisesRegex(ValueError, "другой дате"):
                    identify(changed)
        frame["funds"][0]["first_session"] = NEXT
        with self.assertRaisesRegex(ValueError, "начало окна позже"):
            identify(frame)

    def test_future_changes_leave_first_result_intact(self):
        first = snapshot(extra=(("AA", "88", "early"),))
        expected = identify(first)
        for ticker, identifier in (("AA", "99"), ("BB", "88")):
            identify(snapshot(NEXT, (ticker,), ((ticker, identifier, "early"),)))
            self.assertEqual(identify(first), expected)

    def test_import_with_arbitrary_module_name(self):
        spec = spec_from_file_location("r126_integration", Path(__file__).with_name("api.py"))
        api = module_from_spec(spec)
        spec.loader.exec_module(api)
        self.assertEqual(api.identify(snapshot()), identify(snapshot()))


class HistoryTest(unittest.TestCase):
    def test_exit_return_and_dated_changes_in_both_directions(self):
        history = History()
        first = identify(snapshot(extra=(("AA", "81", "early"),)))
        second = identify(snapshot(NEXT, ("BB",), (("BB", "81", "verified"),)))
        third = identify(snapshot(LATER, ("AA",), (("AA", "82", "early"),)))
        self.assertIsNone(history.advance(DAY, first)["entered"])
        middle = history.advance(NEXT, second)
        self.assertEqual((middle["entered"], middle["exited"], middle["permno_new_label"]), (1, 1, 1))
        self.assertEqual(lookup(first, "permno", "81"), "AA")
        self.assertEqual(lookup(second, "permno", "81"), "BB")
        end = history.advance(LATER, third)
        self.assertEqual((end["entered"], end["reentered"], end["permno_new_key"]), (1, 1, 1))
        self.assertIsNone(lookup(third, "permno", "81"))
        self.assertEqual(history.examples["REENTRY"]["first_absent_day"], NEXT)
        self.assertEqual(history.examples["permno", "NEW_KEY"]["previous_day"], DAY)
        self.assertEqual(history.examples["permno", "NEW_LABEL"]["previous_ticker"], "AA")

    def test_missing_month_is_not_filled(self):
        history = History()
        history.advance(DAY, identify(snapshot(funds=(("AA", "CUSIP.111", "AA"),))))
        unknown = identify(snapshot(NEXT))
        self.assertEqual(history.advance(NEXT, unknown)["cusip_new_key"], 0)
        self.assertIsNone(lookup(unknown, "cusip", "CUSIP.111"))
        candidate = identify(snapshot(LATER, funds=(("AA", "CUSIP.222", "AA"),)))
        self.assertEqual(history.advance(LATER, candidate)["cusip_new_key"], 1)
        self.assertEqual(history.examples["cusip", "NEW_KEY"]["previous_day"], DAY)

    def test_coverage_union_and_reasons(self):
        result = identify(snapshot(
            members=("AA", "BB", "CC", "DD"),
            extra=(("AA", "81", "early"), ("BB", "82", "early"),
                   ("DD", "83", "early"), ("DD", "84", "verified")),
            funds=(("BB", "CUSIP.111", "BB"), ("CC", "CUSIP.222", "CC")),
        ))
        coverage = _coverage(result)
        self.assertEqual(coverage["members"], 4)
        self.assertEqual(coverage["permno_unique"], 2)
        self.assertEqual(coverage["cusip_unique"], 2)
        self.assertEqual(coverage["both"], 1)
        self.assertEqual(coverage["added_by_cusip"], 1)
        self.assertEqual(coverage["addressable"], 3)
        self.assertEqual(coverage["unaddressable"], 1)
        self.assertEqual(coverage["permno_ambiguous"], 1)


if __name__ == "__main__":
    unittest.main()
