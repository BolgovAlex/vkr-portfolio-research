import unittest

from adapter import MarketIssue
from gaps import gap_tables


SIGNAL = "2020-04-30"
DATES = ["2020-05-01", "2020-05-04", "2020-05-05"]
ACTIVE_ISSUE = "CUSIP.111111111"
OLD_ISSUE = "CUSIP.222222222"


def inputs():
    ids = [ACTIVE_ISSUE, OLD_ISSUE]
    grid = {SIGNAL: (DATES, ids)}
    universe = {
        (SIGNAL, issue): {"signal": SIGNAL, "security_id": issue, "active": str(int(issue == ACTIVE_ISSUE))}
        for issue in ids
    }
    marks = {
        (SIGNAL, issue): {
            **universe[SIGNAL, issue], "next_session": DATES[0], "nominal_mark_admitted": "1",
            "mark_usd": "100.00", "mark_status": "conditional_nominal_close", "admission": "CONDITIONAL",
        }
        for issue in ids
    }
    closes = {
        (SIGNAL, date, issue): {
            "signal": SIGNAL, "date": date, "security_id": issue,
            "source_rows": "1", "source_status": "conditional_nominal_vendor_close", "source_close_usd": "101.00",
            "share_factor_from_anchor": "1.0", "cash_failure": "false", "basis_failure": "false",
            "unit": "USD", "unit_evidence": "nominal_close_candidate_usd", "admissible": "OK",
            "admissible_close_usd": "101.00", "reason": "",
        }
        for date in DATES for issue in ids
    }
    execution = {(SIGNAL, DATES[0], issue): closes[SIGNAL, DATES[0], issue].copy() for issue in ids}
    coverage = {
        key: {"signal": key[0], "date": key[1], "security_id": key[2], "source_observation": "NO_SOURCE_ROW", "event_rows": "0"}
        for key in closes
    }
    return grid, universe, marks, closes, execution, coverage, {}


def close_needs_gap(row, held, order):
    return bool((row["close_if_held_before"] and held > 0) or (row["close_if_nonzero_order"] and order != 0))


class GapsTest(unittest.TestCase):
    def test_later_old_gap_disappears_after_full_exit(self):
        grid, universe, marks, closes, execution, coverage, events = inputs()
        closes.pop((SIGNAL, DATES[1], OLD_ISSUE))
        tables = gap_tables(grid, universe, marks, closes, execution, coverage, events)
        gap, = tables["gaps.csv"]
        self.assertEqual(gap["first_possible_date"], DATES[1])
        self.assertTrue(close_needs_gap(gap, held=1, order=0))
        self.assertFalse(close_needs_gap(gap, held=0, order=0))
        self.assertEqual(tables["gaps_by_window.csv"][0]["old_close_known"], 2)
        self.assertEqual(tables["first_dependencies.csv"][1]["security_id"], OLD_ISSUE)

    def test_first_session_needs_close_for_new_order_and_existing_position(self):
        grid, universe, marks, closes, execution, coverage, events = inputs()
        key = (SIGNAL, DATES[0], ACTIVE_ISSUE)
        closes.pop(key)
        execution.pop(key)
        gap, = gap_tables(grid, universe, marks, closes, execution, coverage, events)["gaps.csv"]
        self.assertTrue(close_needs_gap(gap, held=0, order=1))
        self.assertTrue(close_needs_gap(gap, held=1, order=-1))
        self.assertFalse(close_needs_gap(gap, held=0, order=0))
        self.assertEqual(gap["execution_if_nonzero_order"], 1)

    def test_same_issue_combines_three_sources_and_dates_mark_at_signal(self):
        grid, universe, marks, closes, execution, coverage, events = inputs()
        key = (SIGNAL, DATES[0], OLD_ISSUE)
        closes.pop(key)
        execution.pop(key)
        marks.pop((SIGNAL, OLD_ISSUE))
        tables = gap_tables(grid, universe, marks, closes, execution, coverage, events)
        gap, = tables["gaps.csv"]
        self.assertEqual(gap["first_possible_date"], SIGNAL)
        self.assertEqual(gap["date"], DATES[0])
        self.assertEqual(gap["signal_mark_if_held"], 1)
        self.assertEqual(gap["signal_mark_if_active"], 0)
        self.assertTrue(gap["close_issue"] and gap["signal_mark_issue"] and gap["execution_issue"])
        summary = tables["gaps_by_window.csv"][0]
        self.assertEqual((summary["repair_keys"], summary["execution_unknown"], summary["signal_mark_unknown"]), (1, 1, 1))

    def test_event_join_needs_full_key_and_retains_unknown_close(self):
        grid, universe, marks, closes, execution, coverage, events = inputs()
        key = (SIGNAL, DATES[2], ACTIVE_ISSUE)
        closes.pop(key)
        event = {"event_type": "dividends", "source_status": "unresolved_cash_amount_or_payment", "usability": "STOP"}
        events["2020-04-01", DATES[2], ACTIVE_ISSUE] = [event]
        gap, = gap_tables(grid, universe, marks, closes, execution, coverage, events)["gaps.csv"]
        self.assertEqual(gap["r25_event_observation"], "NO_SOURCE_ROW")
        self.assertEqual(gap["r25_event_type"], "")
        events[key] = [event]
        coverage[key].update(source_observation="REPORTED", event_rows="1")
        gap, = gap_tables(grid, universe, marks, closes, execution, coverage, events)["gaps.csv"]
        self.assertEqual(gap["r25_event_usability"], "STOP")
        self.assertEqual(gap["status"], "UNKNOWN")

    def test_known_execution_and_close_conflict_stops(self):
        grid, universe, marks, closes, execution, coverage, events = inputs()
        row = execution[SIGNAL, DATES[0], ACTIVE_ISSUE]
        row.update(source_close_usd="102.00", admissible_close_usd="102.00")
        with self.assertRaises(MarketIssue) as context:
            gap_tables(grid, universe, marks, closes, execution, coverage, events)
        self.assertEqual(context.exception.status, "STOP")


if __name__ == "__main__":
    unittest.main()
