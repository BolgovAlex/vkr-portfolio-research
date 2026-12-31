import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130.results.sol_3.api import DELAYS, FIELDS, SessionCalendar, calendar, measure
from r130.results.sol_3.audit import MODES, _well_supported, collect, coverage


OLD = "2021-10-29"
ENTRY = "2021-11-01"
MID = "2021-11-15"
GAP = "2021-11-16"
END = "2021-11-30"
SHARED = "2021-12-01"
PAY = "2021-12-02"
LAST = "2021-12-31"
SID = "CUSIP.ZZ0000001"
OTHER = "CUSIP.ZZ0000002"
SESSIONS = SessionCalendar((
    OLD, ENTRY, MID, GAP, END, SHARED, PAY, "2021-12-03", "2021-12-06",
    "2021-12-07", "2021-12-08", "2021-12-09", LAST,
))


def signal(day=OLD, **members):
    return dict(day=day, members={ticker: dict(cusip=sid) for ticker, sid in members.items()})


def nominal(day, anchor=OLD, kind="path", sid=SID, **extra):
    return (dict(anchor=anchor, date=day, kind=kind, security_id=sid, factor="1",
                 basis_failure=False, cash_failure=False, price=None) | extra)


def dividend(day, payable, *, anchor=OLD, cash="0.50", **extra):
    return (dict(source="base", day=day, date=day, signal_date=anchor, security_id=SID,
                 source_symbol="TEST", event_type="dividends",
                 event_status="cash_amount_and_payable_supported", cash_usd=cash,
                 payable_on=payable) | extra)


def frames():
    before = SESSIONS.days[:5]
    after = SESSIONS.days[4:]
    first = dict(start=OLD, day=END, span=before, actions=[],
                 nominal=[nominal(ENTRY, kind="entry"), *(nominal(d) for d in before[1:])])
    following = dict(start=END, day=LAST, span=after, actions=[],
                     nominal=[nominal(SHARED), nominal(SHARED, END, "entry"),
                              *(nominal(d, END) for d in after[1:])])
    return first, following


class CalendarTests(unittest.TestCase):
    def test_calendar_counts_are_units_and_only_positive_sizes_are_applied(self):
        x, y = frames()
        x["actions"] = [dividend(ENTRY, PAY), dividend(MID, END), dividend(END, PAY)]
        s = signal(A=SID, Z=OTHER, U=None)
        q = {"A": 25, "Z": 0, "U": None}
        before = deepcopy((s, q, x, y))
        metrics = calendar(s, q, x, y, SESSIONS)
        self.assertEqual(list(metrics), list(FIELDS))
        self.assertEqual(metrics, dict(missing=1, positive=1, elapsed=1, pending=1,
                                       unknown=0, shared=0, unresolved=0))
        detail, rights, decision = measure(s, q, x, y, SESSIONS)
        self.assertEqual((s, q, x, y), before)
        self.assertEqual(detail["entry_excluded"], 1)
        self.assertEqual([r.amount for r in rights], [Fraction(25, 2)] * 2)
        self.assertEqual([rights[0].status(decision, d) for d in DELAYS], ["elapsed", "pending", "pending"])

    def test_missing_expected_session_and_late_loss_of_unit(self):
        x, y = frames()
        x["nominal"] = [r for r in x["nominal"] if r["date"] != GAP]
        x["actions"] = [dividend(MID, PAY), dividend(GAP, PAY), dividend(END, PAY)]
        counts, rights, _ = measure(signal(A=SID), {"A": 4}, x, y, SESSIONS)
        self.assertEqual((counts["pending"], counts["session_gap_paths"], counts["unresolved"]), (3, 1, 1))
        self.assertEqual((counts["amount_known"], counts["amount_unknown"]), (1, 2))
        self.assertEqual([r.amount for r in rights], [Fraction(2), None, None])

    def test_common_session_is_old_only_and_future_rows_do_not_enter(self):
        x, y = frames()
        y["actions"] = [dividend(SHARED, PAY), dividend(SHARED, PAY, anchor=END)]
        old = calendar(signal(A=SID), {"A": 2}, x, y, SESSIONS)
        new = calendar(signal(END, A=SID), {"A": 3}, y, None, SESSIONS)
        self.assertEqual((old["pending"], old["shared"], new["pending"], new["shared"]), (0, 1, 0, 0))
        y["actions"].append(dividend(PAY, LAST, anchor=END, cash="999"))
        y["nominal"] = [row for row in y["nominal"] if row["date"] != PAY]
        self.assertEqual(calendar(signal(A=SID), {"A": 2}, x, y, SESSIONS), old)
        y["nominal"] = [row for row in y["nominal"] if row["date"] == SHARED]
        y["actions"] = [row for row in y["actions"] if row["day"] == SHARED]
        self.assertEqual(calendar(signal(A=SID), {"A": 2}, x, y, SESSIONS), old)

    def test_accrued_right_survives_exit_from_following_frame(self):
        x, y = frames()
        x["actions"] = [dividend(MID, PAY)]
        y["nominal"] = []
        counts, rights, decision = measure(signal(A=SID), {"A": 10}, x, y, SESSIONS)
        self.assertEqual((counts["pending"], counts["unresolved"], counts["shared"]), (1, 1, 0))
        self.assertEqual(rights[0].amount, 5)
        self.assertEqual(rights[0].status(decision, 5), "pending")

    def test_right_censor_and_unknown_date_are_separate(self):
        _, y = frames()
        y["actions"] = [dividend(PAY, None, anchor=END, payable_on_outside=True),
                        dividend("2021-12-03", None, anchor=END),
                        dividend("2021-12-06", LAST, anchor=END)]
        counts, rights, decision = measure(signal(END, A=SID), {"A": 2}, y, None, SESSIONS)
        self.assertEqual((counts["pending"], counts["unknown"], counts["outside_right_edge"]), (1, 1, 1))
        self.assertEqual((counts["amount_and_plan_known"], counts["amount_known_date_unknown"]), (2, 1))
        self.assertEqual([r.status(decision, 0) for r in rights], ["pending", "unknown", "elapsed"])
        self.assertEqual([r.status(decision, 5) for r in rights], ["pending", "unknown", "pending"])

    def test_cash_flag_without_event_and_missing_entry_quantities(self):
        x, y = frames()
        for r in x["nominal"]:
            if r["date"] == MID:
                r["cash_failure"] = None
        counts, claims, _ = measure(signal(A=SID, U=None), {"A": 1, "U": None}, x, y, SESSIONS)
        self.assertEqual((counts["missing"], counts["unresolved"], counts["cash_gap_without_record_paths"]),
                         (1, 1, 1))
        self.assertEqual(claims, ())
        counts, _, _ = measure(signal(A=SID, B=SID), {"A": 1, "B": 0}, x, y, SESSIONS)
        self.assertEqual((counts["positive"], counts["unresolved"], counts["incompatible_entry_paths"]),
                         (1, 1, 1))

    def test_invalid_key_type_boundary_and_duplicates(self):
        x, y = frames()
        s = signal(A=SID)
        for q in ({}, {"A": False}, {"A": -1}):
            with self.subTest(q=q), self.assertRaises(ValueError):
                calendar(s, q, x, y, SESSIONS)
        with self.assertRaises(ValueError):
            calendar(s, {"A": 1}, x, None, SESSIONS)
        with self.assertRaises(ValueError):
            calendar(s, {"A": 1}, x | {"span": (OLD, END)}, y, SESSIONS)
        with self.assertRaises(ValueError):
            calendar(s, {"A": 1}, x | {"nominal": x["nominal"] * 2}, y, SESSIONS)


class ReportTests(unittest.TestCase):
    def test_each_selection_precedes_its_account_frame(self):
        x, y = frames()
        selected = set()

        def choices():
            for anchor in (OLD, END):
                selected.add(anchor)
                yield signal(anchor, A=SID), {mode: {"A": Fraction(1, 10)} for mode in MODES}

        def accounts():
            for frame in (x, y):
                self.assertIn(frame["start"], selected)
                yield frame

        with patch("r130.results.sol_3.audit.lots", return_value={"A": {"quantity": 0}}):
            rows, values = collect(choices(), accounts(), SESSIONS)
        self.assertEqual(len(values), 4)
        self.assertEqual([r["status"] for r in rows], ["NO_POSITIVE_QUANTITY"] * 4)

    def test_coverage_breaks_and_complete_year_uses_end(self):
        ends = [f"2021-{m:02d}-28" for m in range(1, 13)] + ["2022-01-28", "2022-02-28"]
        rows = [dict(signal=f"start-{i}", end=d, good=i != 12) for i, d in enumerate(ends)]
        data = coverage(rows, lambda r: r["good"])
        self.assertEqual(data["years_with_12"], ["2021"])
        self.assertEqual(data["longest"]["months"], 12)
        self.assertEqual(data["first_gap_after_first"]["end"], "2022-01-28")

    def test_money_publication_checks_differences(self):
        pool = {(OLD, f"TEST{i}", MID): Fraction(i + 1) for i in range(6)}
        cols = {(mode, name): dict(pool) for mode in MODES for name in ("plan_known", "term_unknown", *DELAYS)}
        self.assertTrue(_well_supported(cols))
        cols["C16", 1][OLD, "TEST0", MID] += 1
        self.assertFalse(_well_supported(cols))


if __name__ == "__main__":
    unittest.main()
