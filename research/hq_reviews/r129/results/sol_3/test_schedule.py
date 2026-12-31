import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129.results.sol_3.api import END, UNKNOWN, SessionCalendar, assess, schedule
from r129.results.sol_3.audit import analyze, cohort


OLD = "2021-10-29"
ENTRY = "2021-11-01"
MID = "2021-11-15"
NEW = "2021-11-30"
SHARED = "2021-12-01"
DEC2 = "2021-12-02"
DEC6 = "2021-12-06"
DEC30 = "2021-12-30"
SID = "CUSIP.ZZ0000001"
SESSIONS = (
    OLD, ENTRY, MID, NEW, SHARED, DEC2, "2021-12-03",
    DEC6, "2021-12-07", "2021-12-08", "2021-12-09", DEC30, END,
)


def nominal(day, anchor=OLD, kind="path", **updates):
    row = dict(date=day, anchor=anchor, kind=kind, security_id=SID,
               basis_failure=False, cash_failure=False, factor="1", price=None)
    return row | updates


def old_series(days=(ENTRY, MID, NEW, SHARED)):
    return [nominal(ENTRY, kind="entry"), *(nominal(day) for day in days)]


def dividend(day, pay, rate="0.50", anchor=OLD, source="base", **updates):
    row = dict(source=source, day=day, date=day, signal_date=anchor, security_id=SID,
               source_symbol="TEST", event_type="dividends",
               event_status="cash_amount_and_payable_supported", cash_usd=rate, payable_on=pay)
    return row | updates


class ScheduleTests(unittest.TestCase):
    def test_calendar_date_and_openings(self):
        days = [ENTRY, MID, NEW, SHARED]
        rows = old_series()
        actions = [
            dividend(MID, "2021-12-04", "0.75"),
            dividend(NEW, NEW, "0"),
            dividend(SHARED, END, "1"),
        ]
        before = deepcopy((days, rows, actions))
        weekend, same_day, cutoff = schedule(OLD, NEW, SID, days, rows, actions, SESSIONS)
        self.assertEqual((days, rows, actions), before)
        self.assertEqual((weekend["payable_on"], weekend["first_session"], weekend["next_open"]),
                         ("2021-12-04", DEC6, DEC6))
        self.assertEqual(weekend["amount_usd"], Fraction(3, 4))
        self.assertEqual((same_day["first_session"], same_day["next_open"]), (NEW, SHARED))
        self.assertEqual(same_day["amount_usd"], 0)
        self.assertEqual((cutoff["first_session"], cutoff["next_open"]), (END, None))
        self.assertIn("NEXT_OPEN_OUTSIDE_WINDOW", cutoff["reason"])
        self.assertTrue(all(c["spendable"] == UNKNOWN for c in (weekend, same_day, cutoff)))

    def test_expected_gap_carries_earlier_right_and_blocks_new_amount(self):
        gap = "2021-11-16"
        days = [ENTRY, MID, gap, NEW, SHARED]
        actions = [dividend(MID, DEC2), dividend(gap, DEC2), dividend(NEW, DEC2)]
        records = schedule(OLD, NEW, SID, days, old_series(), actions, sorted((*SESSIONS, gap)))
        self.assertEqual([r["amount_usd"] for r in records], [Fraction(1, 2), None, None])
        self.assertEqual([r["first_session"] for r in records], [DEC2, DEC2, DEC2])
        self.assertEqual([r["reason"] for r in records[1:]], ["UNKNOWN_ENTITLED_QUANTITY"] * 2)

    def test_cash_flag_without_event_is_unresolved_but_creates_no_right(self):
        rows = [r | {"cash_failure": None} if r["date"] == MID else r for r in old_series()]
        state, records = assess(
            OLD, NEW, SID, [ENTRY, MID, NEW, SHARED], rows, [], SessionCalendar(SESSIONS)
        )
        self.assertEqual(records, [])
        self.assertEqual(state["cash_terms_unresolved"], [MID])
        self.assertEqual(state["old_quantity"], Fraction(1))

    def test_amount_date_and_right_edge_are_independent(self):
        actions = [
            dividend(MID, None),
            dividend(NEW, DEC2, rate=None),
            dividend(SHARED, None, rate=None, payable_on_outside=True),
        ]
        records = schedule(OLD, NEW, SID, [ENTRY, MID, NEW, SHARED], old_series(), actions, SESSIONS)
        self.assertEqual(
            [(r["amount_usd"], r["payable_on"], r["first_session"]) for r in records],
            [(Fraction(1, 2), None, None), (None, DEC2, DEC2), (None, None, None)],
        )
        self.assertIn("PAYMENT_OUTSIDE_WINDOW", records[-1]["reason"])

    def test_entry_anchor_conflict_and_structural_duplicate(self):
        rows = old_series() + [nominal(SHARED, NEW, "entry")]
        actions = [dividend(ENTRY, DEC2), dividend(SHARED, DEC2), dividend(SHARED, DEC2, "1", NEW)]
        records = schedule(OLD, NEW, SID, [ENTRY, MID, NEW, SHARED], rows, actions, SESSIONS)
        self.assertEqual(len(records), 1)
        self.assertIsNone(records[0]["amount_usd"])
        self.assertEqual(records[0]["reason"], "ANCHOR_EVENT_CONFLICT")
        for bad_rows, bad_actions, bad_sessions in (
            (rows + rows[:1], actions, SESSIONS),
            (rows, actions + actions[:1], SESSIONS),
            (rows, actions, (NEW, NEW)),
        ):
            with self.subTest(rows=len(bad_rows), actions=len(bad_actions), sessions=len(bad_sessions)):
                with self.assertRaises(ValueError):
                    schedule(OLD, NEW, SID, [ENTRY, MID, NEW, SHARED], bad_rows, bad_actions, bad_sessions)
        with self.assertRaisesRegex(ValueError, "NONEMPTY"):
            schedule(OLD, NEW, SID, [], [], [], SESSIONS)

    def test_split_rebases_old_units_without_creating_cash(self):
        days = [ENTRY, MID, NEW, SHARED]
        rows = [r | {"factor": "2"} if r["date"] >= MID else r for r in old_series()]
        split = dividend(MID, None, event_type="splits", split_ratio="2",
                         event_status="quantity_split_with_document")
        records = schedule(OLD, NEW, SID, days, rows, [split, dividend(NEW, DEC2)], SESSIONS)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["amount_usd"], Fraction(1))


def two_frames():
    first_days = SESSIONS[:4]
    second_days = SESSIONS[3:]
    first = dict(start=OLD, day=NEW, span=first_days,
                 nominal=old_series(first_days[1:]),
                 actions=[dividend(MID, END), dividend(NEW, NEW)])
    second = dict(start=NEW, day=END, span=second_days,
                  nominal=[nominal(SHARED), nominal(SHARED, NEW, "entry"),
                           *(nominal(d, NEW) for d in second_days[1:])],
                  actions=[dividend(SHARED, "2021-12-04"),
                           dividend(SHARED, "2021-12-04", anchor=NEW),
                           dividend(DEC30, END, anchor=NEW)])
    return first, second


class AuditTests(unittest.TestCase):
    def test_carry_delay_next_decision_and_common_day(self):
        result = analyze(two_frames(), (OLD, NEW, END), SESSIONS)
        totals = result["summary"]["totals"]
        scenarios = result["summary"]["scenarios"]
        self.assertEqual(totals["claims"], 4)
        self.assertEqual(totals["entry_dividends_excluded"], 1)
        self.assertEqual([scenarios[str(d)]["pending_at_decision"] for d in (0, 1, 5)], [1, 3, 3])
        self.assertEqual([scenarios[str(d)]["new_on_shared_session"] for d in (0, 1, 5)], [1, 1, 1])
        self.assertEqual([scenarios[str(d)]["right_censored"] for d in (0, 1, 5)], [0, 2, 2])
        self.assertEqual([scenarios[str(d)]["earlier_cohort_decision_overlaps"] for d in (0, 1, 5)],
                         [0, 1, 1])
        timeline = {row["day"]: row for row in result["timeline"]}
        self.assertEqual(timeline[NEW]["plan_due_d0"], 1)
        self.assertEqual(timeline[SHARED]["plan_due_d1"], 1)
        self.assertEqual(timeline[DEC6]["plan_due_d0"], 1)
        self.assertEqual(timeline[END]["plan_due_d5"], 1)
        self.assertEqual(timeline[END]["pending_d5"], 2)
        self.assertEqual(result["cohorts"][-1]["shared_session"], UNKNOWN)

    def test_lookahead_is_cut_at_common_session(self):
        first, second = two_frames()
        calendar = SessionCalendar(SESSIONS)
        positions = dict(zip(SESSIONS, range(len(SESSIONS)), strict=True))
        cutoff = cohort(first, second, positions, calendar)
        second["actions"][-1]["cash_usd"] = "9999"
        second["nominal"][-1]["factor"] = "9999"
        self.assertEqual(cohort(first, second, positions, calendar), cutoff)
        second["actions"] = [s for s in second["actions"] if s["day"] == SHARED]
        second["nominal"] = [s for s in second["nominal"] if s["date"] == SHARED]
        self.assertEqual(cohort(first, second, positions, calendar), cutoff)

    def test_no_path_is_unknown_and_after_window_is_pending_by_model(self):
        first, second = two_frames()
        first["nominal"] = []
        second["nominal"] = [r for r in second["nominal"] if r["anchor"] == NEW]
        second["actions"] = [dividend(DEC30, None, None, anchor=NEW, payable_on_outside=True)]
        result = analyze((first, second), (OLD, NEW, END), SESSIONS)
        self.assertEqual(result["cohorts"][0]["pending_at_decision"], UNKNOWN)
        self.assertEqual(result["summary"]["months_without_old_entry"], 1)
        self.assertEqual(result["timeline"][1]["cohort_coverage"], UNKNOWN)
        for metrics in result["summary"]["scenarios"].values():
            self.assertEqual(metrics["right_censored"], 1)
            self.assertEqual(metrics["shifted_outside_window"], 0)
            self.assertEqual(metrics["pending_unknown_amount_at_decision"], 1)


if __name__ == "__main__":
    unittest.main()
