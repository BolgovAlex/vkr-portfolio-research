import unittest
from copy import deepcopy

from availability import AvailabilityError, availability_tables, dependency_rows


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.signal = "2020-05-29"
        self.first = "2020-06-01"
        self.second = "2020-06-12"
        self.proposed = (self.signal, self.second, "X")
        self.old = (self.signal, self.first, "Y")
        grid = {self.signal: ([self.first, self.second], ["X", "Y"])}
        marks = [
            {"signal": self.signal, "security_id": "X", "active": "1",
             "nominal_mark_admitted": "1", "mark_usd": "100.00"},
            {"signal": self.signal, "security_id": "Y", "active": "0", "nominal_mark_admitted": "0"},
        ]
        closes = [self.close(day, issue) for day in (self.first, self.second) for issue in ("X", "Y")]
        execution = [self.close(self.first, issue) for issue in ("X", "Y")]
        gaps = [
            dict(self.close(self.second, "X"), symbol="X", status="UNKNOWN", cohort="ACTIVE",
                 applicability="NEEDED_IF_HELD", close_issue="CASH_FAILURE", r25_event_usability="STOP"),
            dict(self.close(self.first, "Y"), symbol="Y", status="UNKNOWN", cohort="OLD",
                 applicability="ZERO_WITHOUT_ENTRY", signal_mark_issue="SOURCE_MISSING",
                 close_issue="SOURCE_MISSING", execution_issue="SOURCE_MISSING"),
        ]
        thresholds = [
            dict(gap, source_status="UNKNOWN", baseline_applicability=gap["applicability"], condition="TEST")
            for gap in gaps
        ]
        trace = [{"signal": self.signal, "execution": self.first, "security_id": issue} for issue in ("X", "Y")]
        self.inputs = grid, marks, closes, execution, gaps, thresholds, trace, {self.proposed}

    def close(self, day, issue):
        key = self.signal, day, issue
        row = {"signal": self.signal, "date": day, "security_id": issue}
        if key == self.proposed:
            return dict(row, admissible="UNKNOWN", reason="CASH_FAILURE", cash_failure="true")
        if key == self.old:
            return dict(row, admissible="UNKNOWN", reason="SOURCE_MISSING", cash_failure="false")
        return dict(row, admissible="OK", admissible_close_usd="101.00", cash_failure="false")

    def test_metadata_keeps_source_gaps_and_first_session_scope(self):
        original = deepcopy(self.inputs)
        result = availability_tables(*self.inputs)
        first, second = result["daily_availability.csv"]
        self.assertEqual(self.inputs, original)
        for row in first, second:
            self.assertEqual(row["baseline_close_admitted"], 1)
            self.assertEqual(row["proposal_only_close_admitted"], 1)
            self.assertEqual(row["baseline_close_unknown"], 1)
            self.assertEqual(row["proposal_only_close_unknown"], 1)
            self.assertEqual(row["proposals_applied"], 0)
        self.assertEqual((first["mark_unknown"], first["execution_unknown"], first["zero_without_entry"]), (1, 1, 1))
        self.assertEqual((second["mark_keys_at_signal"], second["execution_keys"], second["price_needed_if_held"]),
                         (0, 0, 1))
        self.assertEqual((second["proposal_keys"], second["proposal_authorization"]), (1, "NOT_GRANTED"))
        blocker = result["first_dependencies.csv"][-1]
        self.assertEqual((blocker["first_block_date"], blocker["first_block_status"], blocker["close_status"]),
                         (self.second, "STOP", "UNKNOWN"))
        self.assertEqual(blocker["first_block_stage"], "Права до оценки Close")

    def assert_rejection(self, inputs, status, key):
        with self.assertRaises(AvailabilityError) as caught:
            availability_tables(*inputs)
        self.assertEqual(caught.exception.status, status)
        self.assertEqual(caught.exception.key, key)

    def test_absence_is_unknown_and_duplicate_is_stop(self):
        closes = self.inputs[2]
        key = f"closes/{self.signal}/{self.second}/Y"
        self.assert_rejection((*self.inputs[:2], closes[:-1], *self.inputs[3:]), "UNKNOWN", key)
        self.assert_rejection((*self.inputs[:2], closes + closes[-1:], *self.inputs[3:]), "STOP", key)

    def test_known_price_and_mismatched_overlay_are_rejected(self):
        self.assert_rejection((*self.inputs[:-1], self.inputs[-1] | {(self.signal, self.first, "X")}),
                              "STOP", f"proposals/{self.signal}/{self.first}/X")
        thresholds = [dict(self.inputs[5][0], cohort="OLD"), self.inputs[5][1]]
        self.assert_rejection((*self.inputs[:5], thresholds, *self.inputs[6:]),
                              "STOP", f"gap_reachability/{self.signal}/{self.second}/X")

    def test_incomplete_proposal_retains_exact_unknown_key(self):
        self.assert_rejection((*self.inputs[:-1], set()), "UNKNOWN", f"proposals/{self.signal}/{self.second}/X")

    def test_dates_distinguish_omission_refusal_and_later_basis(self):
        march_key = ("2020-02-28", "2020-03-13", "MARCH")
        basis_key = ("2020-10-30", "2020-11-17", "BASIS")
        grid = {
            "2020-02-28": (["2020-03-02", "2020-03-31"], ["MARCH"]),
            "2020-03-31": (["2020-04-01", "2020-04-30"], ["APRIL"]),
            "2020-04-30": (["2020-05-01"], ["APRIL"]),
        }
        gaps = {
            march_key: {"symbol": "MARCH", "r25_event_usability": "STOP"},
            basis_key: {"symbol": "BASIS", "r25_event_type": "splits"},
        }
        thresholds = {
            march_key: {"condition": "FIRST_EXIT_WINDOW_IF_SALE_REFUSED", "first_exit_session": "2020-03-02",
                        "stop_at_next_signal_if_first_exit_refused": "2020-03-31",
                        "first_exit_refused_above_cents": "20", "first_exit_refused_above_bp": "200"},
            basis_key: {"condition": "AFTER_FIRST_EXIT_WINDOW", "first_exit_session": "2020-07-01",
                        "stop_at_next_signal_if_first_exit_refused": "2020-07-31",
                        "first_exit_refused_above_cents": "30", "first_exit_refused_above_bp": "300"},
        }
        trace = {
            ("2020-03-31", "2020-04-01", "APRIL"): {
                "status": "STOP_AT_NEXT_SIGNAL_IF_HELD", "symbol": "APRIL",
                "execution_cents": "890", "sell_limit_cents": "900",
            },
        }
        rows = {r["case"]: r for r in dependency_rows(grid, gaps, thresholds, trace, set())}
        omitted = rows["OMITTED_REQUIRED_EXIT"]
        refused = rows["PRICE_AFTER_REQUIRED_EXIT_REFUSAL"]
        limit = rows["REQUIRED_EXIT_REJECTED"]
        basis = rows["BASIS_AFTER_EARLIER_EXIT"]
        self.assertLess(omitted["first_block_date"], refused["trigger_date"])
        self.assertEqual(refused["first_block_date"], refused["close_date"])
        self.assertLess(refused["first_block_date"], refused["next_decision_stop_if_held"])
        self.assertEqual(limit["first_block_date"], "2020-04-30")
        self.assertLess(basis["first_block_date"], basis["close_date"])


if __name__ == "__main__":
    unittest.main()
