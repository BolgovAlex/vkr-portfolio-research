"""Граничные пробы для дневных расчетов, разрывов, кассы и знаменателей."""
from collections import Counter
from fractions import Fraction
from itertools import product
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

MODULE = Path(__file__).resolve().parent
sys.path.insert(0, str(MODULE))

from audit_a27 import audit_day, one_flow
from episodes import episodes, sign, union_status
from inputs_a27 import Book, D, END, Fill, MODELS, ORIGIN, ZERO, git, read_inputs
from ledger_a27 import AccountDay, audit_account
from market_a27 import validate_scope
from report_a27 import episode_report
from verify import calculate


REPO = subprocess.check_output(["git", "-C", str(MODULE), "rev-parse", "--show-toplevel"], text=True).strip()
DAY = "2020-01-02"
NEXT = "2020-01-03"
MON = "2020-01-06"
TUE = "2020-01-07"
SESSION = {"close_at_utc": f"{DAY}T21:00:00Z", "daily_bar_available_at_utc": f"{DAY}T21:15:00Z"}


def account(held):
    return AccountDay(held, frozenset(), D(20), ZERO, ZERO, 0,
                      ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, {}, ())


def mock_archive(count, equity=D(80)):
    return {"nav_usd": D(100), "marked_positions_usd": equity, "settled_cash_usd": D(100) - equity,
            "unsettled_sales_usd": ZERO, "dividend_receivables_usd": ZERO, "position_count": count,
            "receivable_count": 0}


def quote(price):
    return {"price": D(price), "source": "daily_marks", "anchor": ORIGIN, "reason": ""}


def dividend(kind, amount=None, pay="", reason=""):
    return {"kind": kind, "ratio": D(1) if kind == "dividends" else None,
            "amount": amount, "pay": pay, "source": "test-S04", "reason": reason}


class BoundaryProbes(unittest.TestCase):
    def test_exact_caps(self):
        held = {str(i): D(1) for i in range(8)}
        book = Book("H", {DAY: mock_archive(8)}, {}, {})
        day, issues = audit_day(book, DAY, SESSION, account(held), None,
                                {(DAY, sid): quote(10) for sid in held}, False, True)
        self.assertEqual((day["stock_slack_usd"], day["stock_status"], day["name_status"], day["proof"]),
                         (ZERO, "OK", "OK", "exact"))
        self.assertTrue(all(x["name_slack_usd"] == 0 and x["status"] == "OK" for x in issues.values()))

    def test_missing_dated_mark_keeps_proven_checks(self):
        book = Book("H", {DAY: mock_archive(2)}, {}, {})
        state = account({"A": D(1), "B": D(1)})
        for known_price, expected in ((10, "UNKNOWN"), (11, "EXCESS")):
            with self.subTest(known_price=known_price):
                day, issues = audit_day(book, DAY, SESSION, state, None,
                                        {(DAY, "A"): quote(known_price), (ORIGIN, "B"): quote(12)}, False, False)
                self.assertEqual((day["proof"], day["stock_status"], day["name_status"], day["either_status"]),
                                 ("UNKNOWN", "OK", expected, expected))
                self.assertEqual(day["known_equity_usd"], known_price)
                self.assertEqual(issues["B"]["mark_gap"], "missing_dated_close")
                self.assertIsNone(issues["B"]["name_slack_usd"])
        day, issues = audit_day(book, DAY, SESSION, state, None, {}, False, False)
        self.assertEqual((day["worst_known_issue"], day["name_status"]), ("", "UNKNOWN"))
        self.assertIsNone(day["minimum_known_name_slack_usd"])

    def test_sale_exit_needs_no_mark(self):
        fill = Fill("A", D(-2), D(15), D("0.009"), D(14))
        book = Book("H", {DAY: mock_archive(0, ZERO)}, {}, {DAY: (fill,)})
        _, issues = audit_day(book, DAY, SESSION, account({}), account({"A": D(2)}), {}, False, True)
        p0, p1 = {"quantity": D(2), "mark_usd": D(14), "equity_usd": D(28)}, issues["A"]
        self.assertEqual((p1["quantity"], p1["mark_usd"], p1["equity_usd"], p1["status"]), (ZERO, None, ZERO, "OK"))
        flow = one_flow(p0, p1, fill, D(1))
        self.assertEqual((flow["realized_sale_effect_usd"], flow["equity_quantity_effect_usd"],
                          flow["own_commission_usd"]), (D(2), D(-28), D("0.009")))

    def test_switch_worst_and_signal_keep_same_issue_episode(self):
        dates = [ORIGIN, DAY, NEXT, MON, TUE]
        pairs = [(5, 5), (-4, -1), (-2, -8), (0, -2), (1, 0)]
        data, issue_rows = {}, {}
        for model in MODELS:
            for i, date in enumerate(dates):
                a, b = map(D, pairs[i]) if model == "H" else (D(5), D(5))
                name_status = union_status((sign(a), sign(b)))
                data[model, date] = {"date": date, "archive_nav_usd": D(100), "stock_status": "OK",
                                     "stock_slack_usd": D(20), "name_status": name_status, "either_status": name_status,
                                     "signal": date in (ORIGIN, NEXT), "execution_session": date == DAY,
                                     "actual_fill_rows": int(date == DAY)}
                issue_rows[model, date] = {
                    "A": {"quantity": D(1), "name_slack_usd": a}, "B": {"quantity": D(1), "name_slack_usd": b},
                }
        rr, events, _, summary = episode_report(dates, data, issue_rows, {ORIGIN: DAY})
        self.assertEqual([(r["security_id"], r["start"], r["lower_sessions"], r["recovery_exact"]) for r in rr],
                         [("A", DAY, 2, MON), ("B", DAY, 3, TUE)])
        self.assertEqual(len([r for r in events if r["constraint"] == "one_issue_10pct"]), 2)
        self.assertEqual(next(r["sessions"] for r in summary if r["book"] == "union_of_dates"), 4)
        self.assertEqual(next(r["sessions"] for r in summary if r["book"] == "all_book_sessions"), 12)

    def test_gap_censor_and_independent_minima(self):
        dates = [ORIGIN, DAY, NEXT, MON, TUE, END]
        points = list(zip((ZERO, D(-5), D(-4), None, D(-3), D(-2)), map(D, (100, 100, 20, 100, 100, 100))))
        first, last = episodes(dates, points)
        self.assertEqual((first["lower_sessions"], last["lower_sessions"]), (2, 2))
        self.assertEqual((first["upper_sessions_within_window"], last["upper_sessions_within_window"]), (5, 5))
        self.assertEqual((first["min_slack_usd_date"], first["min_slack_fraction_date"],
                          first["min_slack_fraction"]), (DAY, NEXT, Fraction(-1, 5)))
        self.assertTrue(first["right_censored"] and last["right_censored"] and not last["start_exact"])
        self.assertEqual(first["earliest_possible_recovery"], MON)
        self.assertIsNone(last["earliest_possible_recovery"])

    def test_exhaustive_duration_window(self):
        dates = ["0", "1", "2", "3", "4", "5", "6"]
        for states in product((ZERO, D(-1), None), repeat=6):
            unknown = [i for i, state in enumerate(states) if state is None]
            filled = []
            for values in product((ZERO, D(-1)), repeat=len(unknown)):
                replay = list(states)
                for i, value in zip(unknown, values):
                    replay[i] = value
                filled.append(replay)
            for interval in episodes(dates, [(v, D(100)) for v in (ZERO, *states)]):
                i = int(interval["start"]) - 1
                observed = []
                for replay in filled:
                    left, right = i, i + 1
                    while left and replay[left - 1] < 0:
                        left -= 1
                    while right < 6 and replay[right] < 0:
                        right += 1
                    observed.append(right - left)
                self.assertEqual((interval["lower_sessions"], interval["upper_sessions_within_window"]),
                                 (min(observed), max(observed)))


class CashProbes(unittest.TestCase):
    dates = (ORIGIN, DAY, NEXT, MON, TUE, END)
    buys = (Fill("A", D(10), D(50), D("0.15"), D(55)),)
    sales = (Fill("A", D(-10), D(52), D("0.156"), D(50)),)

    def ledger(self, term, sell=False):
        fills = {DAY: self.buys, NEXT: self.sales} if sell else {DAY: self.buys}
        book = Book("H", dict.fromkeys(self.dates), {}, fills)
        return audit_account(book, self.dates, {NEXT: {"candidate_first_open_with_proceeds": TUE}},
                             {(NEXT, "A"): term})

    def test_ex_precedes_sale_and_receipt_reclassifies(self):
        ledger, moves = self.ledger(dividend("dividends", D("0.25"), "2020-01-04"), sell=True)
        self.assertEqual((ledger[NEXT].holdings, ledger[NEXT].rights, ledger[NEXT].unsettled), ({}, D("2.50"), D("519.844")))
        self.assertEqual((ledger[MON].paid, ledger[MON].rights, ledger[MON].unsettled), (D("2.50"), ZERO, D("519.844")))
        self.assertEqual((ledger[TUE].released, ledger[TUE].unsettled), (D("519.844"), ZERO))
        self.assertEqual([(m["type"], m["date"]) for m in moves], [
            ("dividend_entitlement", NEXT), ("dividend_payment", MON), ("sale_settlement", TUE),
        ])

    def test_cash_term_unknown_preserves_confirmed_units(self):
        for reason in ("unconfirmed_cash_terms", "unconfirmed_cash_amount_or_pay_date"):
            with self.subTest(reason=reason):
                ledger, moves = self.ledger(dividend("UNKNOWN", reason=reason))
                state = ledger[NEXT]
                self.assertEqual((state.holdings, state.unknown_positions, state.unsettled),
                                 ({"A": D(10)}, frozenset(), ZERO))
                self.assertIsNone(state.settled)
                self.assertIsNone(state.rights)
                self.assertEqual(moves, [])

    def test_confirmed_zero_dividend_is_no_accrual(self):
        ledger, moves = self.ledger(dividend("dividends", ZERO))
        self.assertEqual(ledger[NEXT], ledger[MON])
        self.assertEqual((ledger[NEXT].settled, ledger[NEXT].holdings), (ledger[DAY].settled, {"A": D(10)}))
        self.assertEqual((ledger[NEXT].rights, ledger[NEXT].claim_count), (ZERO, 0))
        self.assertEqual(moves, [])

    def test_projected_dates_and_tampered_pin_stop(self):
        with self.assertRaisesRegex(ValueError, "вне дневного окна"):
            validate_scope({"2021-01-04": {"A"}})

        def changed(repo, *args):
            data = git(repo, *args)
            return data + b"\n" if args[0] == "show" else data

        with patch("inputs_a27.git", side_effect=changed), self.assertRaisesRegex(ValueError, "SHA-256"):
            read_inputs(REPO)


class ReleaseProbes(unittest.TestCase):
    def test_actual_denominators_and_cash_closes(self):
        tables, receipt = calculate(REPO)
        self.assertEqual(Counter(r["book"] for r in tables["initial"]), dict.fromkeys(MODELS, 1))
        self.assertEqual(Counter(r["book"] for r in tables["daily"]), dict.fromkeys(MODELS, 253))
        self.assertEqual(len(tables["union_days"]), 253)
        self.assertEqual(receipt["positive_position_rows"], 7767)
        self.assertEqual(receipt["a25_position_pairs"], 666)
        self.assertEqual(receipt["a25_stage_rows"], 72)
        self.assertEqual(tables["stops"], [])
        self.assertTrue(all(r["proof"] == "exact" for r in tables["episode_boundaries"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
