"""Авторские проверки общего среза и отдельного искусственного счета"""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from run import FIXED_END, HERE, annual_events, cash, input_pins, summarize_months, verify_quarter

FIXED = HERE.parents[1] / "fixed"
STARTING = {"H": 98_029_700, "B": 99_029_700, "M": 98_529_700}


def put(folder, name, rows):
    fields = cash.SCHEMAS[name].split()
    with (folder / f"{name}.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def records(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def change_rows(folder, name, transform):
    put(folder, name, transform(records(folder, name)))


def synthetic(folder):
    days, _, _ = cash.calendar(cash.ROOT, cash.END)
    rights = [
        ("2020-01-10", "2020-01-29", 1_000_000),
        ("2020-01-13", "2020-01-30", 500_000),
        ("2020-02-03", "2020-02-06", 2_000_000),
    ]
    tables = {name: [] for name in cash.SCHEMAS}
    for model in cash.MODELS:
        available, pending, shares = STARTING[model], 0, 1
        for day in days:
            earn = sell = fee = 0
            open_rights = sum(amount for origin, payment, amount in rights if origin <= day < payment)
            if day == "2020-02-03":
                tables["orders"].append(dict(model=model, signal="2020-01-31", date=day, security_id="SYNTH_BUY",
                                             order=100, limit_cents=99, close_cents=100, fill=0, fee_micro=0))
                if model == "H":
                    tables["orders"].append(dict(model=model, signal="2020-01-31", date=day, security_id="SYNTH_RIGHT",
                                                 order=-1, limit_cents=100, close_cents=100, fill=-1, fee_micro=300))
                    sell, fee, shares = 1_000_000, 300, 0
                    pending += sell - fee
            if day == "2020-02-05":
                available += pending
                pending = 0
            for origin, payment, amount in rights:
                if day == origin:
                    earn += amount
                    tables["events"].append(dict(model=model, date=day, security_id="SYNTH_RIGHT", origin=origin,
                                                 action="EARN", amount_micro=amount))
                if day == payment:
                    available += amount
                    tables["events"].append(dict(model=model, date=day, security_id="SYNTH_RIGHT", origin=origin,
                                                 action="PAY_AFTER_TRADE", amount_micro=amount))
            equity = shares * 1_000_000
            if shares:
                tables["positions"].append(dict(model=model, date=day, security_id="SYNTH_RIGHT", shares=shares, cents=100))
            tables["daily"].append(dict(model=model, date=day, cash=available, pending=pending, equity=equity,
                                       rights=open_rights, nav=available + pending + equity + open_rights,
                                       price=0, earned=earn, fee=fee, buy=0, sell=sell))
    for name, rows in tables.items():
        put(folder, name, rows)


class PinnedQuarter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.q = cash.analyze(FIXED, FIXED_END)

    def test_quarter_balances_and_counts(self):
        q = self.q
        self.assertEqual((q["status"], q["end"], q["issues"]), ("OK", FIXED_END, []))
        self.assertEqual([q["summary"][key] for key in ("dates", "valuation_rows", "submitted_orders", "book_decisions",
                                                       "earned_rows", "paid_rows", "no_holding_unknown_terms_rows")],
                         [63, 189, 105, 9, 63, 54, 3])
        self.assertEqual(q["summary"]["signals_without_execution_in_prefix"], ["2020-03-31"])
        self.assertEqual({m: r["open_rights_micro"] for m, r in q["summary"]["terminal"].items()},
                         {"B": 89_640_000, "H": 69_205_000, "M": 70_720_000})
        for row in q["rows"]["daily_liquidity"]:
            self.assertEqual(row["nav_less_cash_micro"], row["open_rights_micro"] + row["equity_micro"] + row["pending_sales_micro"])
            self.assertEqual(row["actual_spendability"], "UNKNOWN")
        self.assertEqual(len(json.loads(json.dumps(q))["rows"]["event_rights"]), 66)

    def test_most_exposed_package_and_dollar_sessions(self):
        minimum = self.q["summary"]["smallest_all_held_reserve"]
        self.assertEqual((minimum["model"], minimum["signal"]), ("M", "2020-02-28"))
        self.assertEqual((minimum["reserve_micro"], minimum["all_held_micro"], minimum["all_held_slack_micro"]),
                         (40_154_312_681, 172_970_000, 213_181_924))
        self.assertTrue(all(r["first_deficit_delay_sessions"] == "NONE" for r in self.q["rows"]["reserve_thresholds"]))
        exposure = {(r["model"], r["delay_sessions"]): r for r in self.q["rows"]["exposure_by_book"]}
        self.assertEqual(exposure["H", 20]["extra_vs_base_micro_usd_sessions"], 5_103_895_000)
        m = next(r for r in self.q["rows"]["cash_scenarios"]
                 if (r["model"], r["signal"], r["delay_sessions"]) == ("M", "2020-02-28", 20))
        self.assertEqual((m["lost_cash_micro"], m["slack_micro"]), (152_490_000, 233_661_924))

    def test_weekend_plan_zero_and_open_terms(self):
        rights = self.q["rows"]["event_rights"]
        fe = [r for r in rights if r["security_id"] == "CUSIP.337932107"]
        self.assertEqual({r["model"]: r["amount_micro"] for r in fe}, {"B": 0, "H": 68_250_000, "M": 64_350_000})
        self.assertEqual({(r["plan"], r["pay_date"], r["first_later_open"]) for r in fe},
                         {("2020-03-01", "2020-03-02", "2020-03-03")})
        dte = [r for r in rights if r["security_id"] == "CUSIP.233331107"]
        self.assertEqual(len(dte), 3)
        self.assertTrue(all(r["amount_micro"] == "UNKNOWN" and r["pretrade_shares"] == 0 for r in dte))

    def test_annual_calendar_and_per_occurrence_sums(self):
        self.assertEqual(len(input_pins(cash.ROOT)), 64)
        rows, scenarios, counts = annual_events(cash.ROOT)
        verify_quarter(self.q, rows)
        self.assertEqual(dict(counts), dict(calendar_keys=10319, no_source_row=10167, registered=152, supported=138,
                                           unresolved=14, after_calendar=13, known_without_next_signal=19))
        one = [r for r in rows if r["first_delay_past_signal"] == 1]
        self.assertEqual((len(one), sum(r["amount_100_micro"] for r in one)), (15, 835_250_000))
        future = [r for r in rows if r["first_delay_past_signal"] == "NO_NEXT_SIGNAL"]
        self.assertEqual({r["origin"][:7] for r in future}, {"2020-12"})
        march31 = next(r for r in one if r["symbol"] == "PEP" and r["next_signal"] == FIXED_END)
        self.assertEqual((march31["model_pay_close"], march31["amount_100_micro"]), (FIXED_END, 95_500_000))
        by_delay = {d: sum(r["extra_held_at_signal_100_micro"] for r in summarize_months(scenarios)
                          if r["month_by"] == "NEXT_SIGNAL" and r["delay_sessions"] == d) for d in cash.DELAYS}
        self.assertEqual(by_delay, {0: 0, 1: 835_250_000, 5: 960_250_000, 20: 1_921_500_000})


class PrefixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        synthetic(self.folder)

    def analyze(self, end=cash.END):
        return cash.analyze(self.folder, end)

    def test_long_synthetic_panel_and_exact_funding_boundary(self):
        result = self.analyze()
        self.assertEqual((result["status"], result["end"], result["summary"]["valuation_rows"]),
                         ("OK", "2020-12-30", 759))
        self.assertEqual(result["summary"]["book_decisions"], 36)
        h = [r for r in result["rows"]["delay_breakpoints"] if r["model"] == "H" and r["signal"] == "2020-01-31"]
        self.assertEqual([(r["delay_sessions"], r["slack_micro"]) for r in h], [(2, 0), (3, -1_000_000)])
        feb = {r["model"]: r for r in result["rows"]["reserve_thresholds"] if r["signal"] == "2020-01-31"}
        self.assertEqual((feb["H"]["first_deficit_delay_sessions"], feb["B"]["first_deficit_delay_sessions"]), (3, "NONE"))
        self.assertEqual((feb["H"]["reserve_micro"], feb["B"]["all_held_slack_micro"]), (99_029_700, 0))
        after = {r["model"]: r["funding"] for r in result["rows"]["cash_scenarios"]
                 if r["delay_sessions"] == 5 and r["signal"] == "2020-02-28"}
        self.assertEqual(after, {"H": "SENSITIVITY_AFTER_BREACH", "B": "FUNDED", "M": "SENSITIVITY_AFTER_BREACH"})

    def test_right_uses_pretrade_quantity_and_pending_sale_excluded(self):
        result = self.analyze("2020-02-06")
        self.assertEqual(result["status"], "OK")
        right = next(r for r in result["rows"]["event_rights"] if (r["model"], r["origin"]) == ("H", "2020-02-03"))
        self.assertEqual((right["pretrade_shares"], right["pay_date"], right["first_later_open"]),
                         (1, "2020-02-06", "2020-02-07"))
        rows = {(r["model"], r["date"]): r for r in result["rows"]["daily_liquidity"]}
        self.assertEqual(rows["H", "2020-02-03"]["open_rights_micro"], 2_000_000)
        self.assertEqual(rows["H", "2020-02-03"]["equity_micro"], 0)
        self.assertEqual(rows["H", "2020-02-03"]["pending_sales_micro"], 999_700)
        self.assertEqual(rows["H", "2020-02-05"]["cash_micro"] - rows["H", "2020-02-03"]["cash_micro"], 999_700)

    def test_first_signal_and_incomplete_window_ignore_future_payloads(self):
        first = self.analyze(cash.START)
        self.assertEqual((first["status"], first["summary"]["book_decisions"], first["summary"]["valuation_rows"]), ("OK", 0, 3))
        base = self.analyze("2020-01-31")
        self.assertEqual(base["summary"]["signals_without_execution_in_prefix"], ["2020-01-31"])
        self.assertEqual(base["summary"]["submitted_orders"], 0)
        change_rows(self.folder, "daily", lambda rows: [dict(r, cash="UNKNOWN") if r["date"] > "2020-01-31" else r for r in rows])
        change_rows(self.folder, "orders", lambda rows: [dict(r, order="INVALID") for r in rows])
        self.assertEqual(self.analyze("2020-01-31"), base)

    def test_one_missing_book_truncates_all_tables(self):
        change_rows(self.folder, "daily", lambda rows: [r for r in rows if (r["model"], r["date"]) != ("B", "2020-02-04")])
        r = self.analyze()
        self.assertEqual((r["status"], r["end"]), ("UNKNOWN", "2020-02-03"))
        self.assertEqual(r["issues"], [{"key": "B/2020-02-04/daily", "reason": "MISSING_BOOK_DATE"}])
        self.assertEqual({x["model"] for x in r["rows"]["daily_liquidity"] if x["date"] == r["end"]}, set(cash.MODELS))

    def test_missing_date_for_all_books_is_detected(self):
        change_rows(self.folder, "daily", lambda rows: [r for r in rows if r["date"] != "2020-01-06"])
        r = self.analyze()
        self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), ("UNKNOWN", "2020-01-03", "MISSING_BOOK_DATE"))

    def test_duplicate_payment_and_conflicting_cash_are_stops(self):
        change_rows(self.folder, "events", lambda rows: rows + [next(r for r in rows if r["action"] == "PAY_AFTER_TRADE")])
        r = self.analyze()
        self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), ("STOP", "2020-01-28", "DUPLICATE_KEY"))
        synthetic(self.folder)
        change_rows(self.folder, "daily", lambda rows: [dict(r, nav=int(r["nav"]) + 1) if r["date"] == "2020-01-29" else r for r in rows])
        r = self.analyze()
        self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), ("STOP", "2020-01-28", "NAV_COMPONENTS_MISMATCH"))

    def test_missing_priced_position_and_non_session_end(self):
        weekend = self.analyze("2020-01-04")
        self.assertEqual((weekend["status"], weekend["end"]), ("UNKNOWN", "2020-01-03"))
        change_rows(self.folder, "positions",
                    lambda rows: [dict(r, cents="UNKNOWN") if r["date"] == "2020-01-06" and r["model"] == "M" else r for r in rows])
        r = self.analyze()
        self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), ("UNKNOWN", "2020-01-03", "MISSING_VALUE"))

    def test_missing_held_source_event_even_if_all_books_omit_it(self):
        for name in cash.SCHEMAS:
            put(self.folder, name, records(FIXED, name))
        change_rows(self.folder, "events", lambda rows: [r for r in rows if (r["date"], r["security_id"])
                                                         != ("2020-02-06", "CUSIP.337932107")])
        r = self.analyze(FIXED_END)
        self.assertEqual((r["status"], r["end"], r["issues"][0]["reason"]), ("UNKNOWN", "2020-02-05", "MISSING_HELD_SOURCE_EVENT"))


if __name__ == "__main__":
    unittest.main()
