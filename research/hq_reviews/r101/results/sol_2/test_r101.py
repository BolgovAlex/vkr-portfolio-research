"""Авторские проверки календаря, переноса и изоляции"""

import csv
from dataclasses import replace
from itertools import chain
import json
from pathlib import Path
import tempfile
import unittest

import run
from calendar_inputs import HORIZONS, add_month, decision_view, diagnostics, index, month_row, span, timeline
from ledger import USD, Claim, State, Step, advance, export_state, initial, instructions, replay, restore_state


ROOT = Path(__file__).resolve().parents[5]


class CalendarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.grid, cls.rows, cls.signals, cls.terminal = diagnostics(ROOT)

    def test_calendar_duplicate_gap_or_invalid_month_stops(self):
        for bad in ([*self.grid[:5], self.grid[4], *self.grid[5:]], [*self.grid[:5], *self.grid[6:]]):
            with self.assertRaises(ValueError):
                timeline(bad)
        with self.assertRaises(ValueError):
            index([{"key":"a"},{"key":"a"}], ("key",))
        self.assertEqual(add_month("2021-12"), "2022-01")
        with self.assertRaises(ValueError):
            add_month("2021-13")

    def test_unknown_early_layer_and_censored_last_decision(self):
        opening, closing = self.rows[0], self.rows[-1]
        self.assertIsNone(opening["s03_keys"])
        self.assertIsNone(opening["s04_complete"])
        self.assertEqual(opening["paths16"], "UNKNOWN")
        self.assertEqual((closing["month"], closing["return_month"]), ("2021-11", "2021-12"))
        self.assertEqual((closing["s04_entry_known"], closing["s04_end_known"], closing["s04_censored"]), (335,0,335))
        self.assertEqual((closing["next_snapshot_status"], closing["next_account_status"]), ("KNOWN","UNKNOWN"))
        self.assertEqual(self.terminal["s03_keys"], 418)
        self.assertFalse(self.terminal["decision_in_scope"])

    def test_spans_counts_full_years_and_tie(self):
        rows = [r for r in self.rows if r["y25"] == "1"]
        self.assertEqual(span(rows, lambda r:r["paths16"] == "YES"),
                         dict(count=136, longest=136, first="2010-07", last="2021-10",
                              full_years=10, consecutive_full_years=10))
        self.assertEqual(span(rows, lambda r:r["paths200"] == "YES"),
                         dict(count=83, longest=69, first="2016-02", last="2021-10",
                              full_years=4, consecutive_full_years=4))
        note = span(rows[:5], lambda r:r["month"] != rows[2]["month"])
        self.assertEqual((note["longest"], note["first"], note["last"]), (2, rows[0]["month"], rows[1]["month"]))

    def test_exact_threshold_and_quarantined_paths(self):
        rule = dict(month="2018-01", return_month="2018-02")
        good = dict(signal_date="2018-01-31", path_status="complete_conditional_holder_path", label_quarantine="0",
                    entry="2018-02-01", end="2018-03-01", quote_status="conditional_nominal_vendor_close",
                    entry_event_status="no_recorded_event", unpriced_days="0", blocked_events="0")
        ruled_out = dict(good, security_id="TEST.Q", label_quarantine="1")
        for minimum in (16, 200):
            with self.subTest(minimum=minimum):
                found = [dict(good, security_id=f"TEST.{i}") for i in range(minimum)]
                row = month_row(rule, "2018-01-31", None, [*found, ruled_out], None, None, {})
                self.assertEqual(row["s04_complete"], minimum)
                self.assertEqual(row[f"paths{minimum}"], "YES")
                row = month_row(rule, "2018-01-31", None, [*found[:-1], ruled_out], None, None, {})
                self.assertEqual(row[f"paths{minimum}"], "BELOW_ON_RECORD")

    def test_modified_or_absent_future_keys_do_not_change_causal_view(self):
        cutoff = "2016-02-29"

        class Future(dict):
            def __getitem__(self, key):
                if key != "signal_date":
                    raise AssertionError("Преждевременное чтение будущего признака")
                return super().__getitem__(key)

        wanted = decision_view(self.signals, cutoff)
        history = [r for r in self.signals if r["signal_date"] <= cutoff]
        self.assertEqual(len(wanted),305)
        self.assertEqual(wanted, decision_view(history, cutoff))
        self.assertEqual(wanted, decision_view(chain(history,[Future(signal_date="2021-12-31")]), cutoff))
        self.assertEqual(decision_view([], cutoff), {})


class LedgerTest(unittest.TestCase):
    def test_all_window_exact_steps_and_pending_at_terminal(self):
        for h in HORIZONS:
            with self.subTest(years=h):
                first = f"{2021-h}-12"
                month = add_month(first)
                calendar = [add_month(month,i) for i in range(12*h)]
                state, rows = replay(initial(first), instructions(calendar))
                self.assertEqual(state.month, "2021-12")
                self.assertEqual(len(rows),12*h)
                last = rows[-1]
                self.assertEqual((last["nav_micro"],last["sales_micro"],last["rights_micro"]),
                                 (100_000*USD+h*39_400_000,599_820_000,15_000_000))
                self.assertEqual(last["cash_micro"],last["nav_micro"]-614_820_000)
                self.assertEqual({c.due for c in state.claims},{"2022-01"})
                self.assertEqual(last["quantity"],0)
                for row in rows:
                    self.assertEqual(row["nav_micro"]-row["prior_nav_micro"], row["earned_micro"]-row["fee_micro"])
                    self.assertEqual(row["nav_micro"],row["cash_micro"]+row["stocks_micro"]+row["sales_micro"]+row["rights_micro"])
                    self.assertEqual(row["expected_delta_micro"],row["earned_micro"]-row["fee_micro"])

    def test_json_restore_and_first_january_receive_before_purchase(self):
        start = initial("2020-12")
        first_year = [add_month("2021-01",i) for i in range(12)]
        last, p = replay(start,instructions(first_year))
        resumed = restore_state(json.loads(json.dumps(export_state(last))))
        self.assertEqual(resumed, last)
        january = next(instructions(["2022-01"]))
        got, step = advance(resumed,january)
        expected, series = replay(start,instructions(first_year+["2022-01"]))
        self.assertEqual(got, expected)
        self.assertEqual(series[:-1],p)
        self.assertEqual(series[-1],step)
        self.assertEqual(step["opening_cash_micro"],last.cash_micro+614_820_000)
        self.assertEqual((step["sale_paid_micro"],step["rights_paid_micro"],step["bought"]),(599_820_000,15_000_000,100))
        self.assertEqual(0,len(got.claims))

    def test_july_right_uses_incoming_shares_and_settles_only_in_august(self):
        state=State("2020-06",0,100,1000)
        july, row=advance(state,next(instructions(["2020-07"])))
        self.assertEqual((row["earned_micro"],row["quantity"],row["cash_micro"]),(25_000_000,60,0))
        self.assertEqual((row["sales_micro"],row["rights_micro"]),(399_880_000,25_000_000))
        aug, follow=advance(july,next(instructions(["2020-08"])))
        self.assertEqual((aug.cash_micro,follow["sales_micro"],follow["rights_micro"]),(424_880_000,0,0))
        self.assertEqual(follow["nav_micro"], row["nav_micro"])

    def test_same_month_sale_funds_only_next_month(self):
        start = State("2020-06", 0, 100, 1000)
        july, row = advance(start, Step("2020-07",1000,1000,buy=1,sell=40,sale_due="2020-08"))
        self.assertEqual((row["status"],row["buy_status"],row["sold"],row["bought"]),
                         ("STOP","INSUFFICIENT_CASH",40,0))
        self.assertEqual(row["cash_micro"],0)
        self.assertGreater(row["early_sale_cash_micro"],10_003_000)
        aug, follow = advance(july, Step("2020-08",1000,1000,buy=1))
        self.assertEqual((follow["buy_status"],follow["sale_paid_micro"],aug.quantity),("OK",399_880_000,61))

    def test_unknown_due_and_price_stop_only_dependent_phases(self):
        claims = (Claim("SALE", 30*USD, "2019-06", None), Claim("RIGHT", 15*USD, "2019-06", "2019-07"))
        incoming = State("2019-06", 0, 100, 1000, claims)
        following, row = advance(incoming, Step("2019-07", None, None, sell=40, sale_due="2019-08",
                                                 right_micro_per_share=250_000, right_due="2019-08"))
        self.assertEqual((row["status"],row["sell_status"],row["rights_paid_micro"],row["earned_micro"]),
                         ("UNKNOWN","PRICE_UNKNOWN",15*USD,25*USD))
        self.assertIsNone(row["nav_micro"])
        self.assertEqual((following.cash_micro, following.quantity), (15*USD,100))
        self.assertEqual(row["sales_micro"],30*USD)
        _, needed = advance(incoming, Step("2019-07",1000,1000,buy=2))
        self.assertEqual(needed["buy_status"],"CASH_UNKNOWN")
        _, proven = advance(incoming, Step("2019-07",1000,1000,buy=1))
        self.assertEqual(proven["buy_status"],"OK")
        self.assertEqual(proven["settlement_status"],"UNKNOWN")

    def test_month_gap_duplicate_and_non_test_symbol_rejected(self):
        start = initial("2020-12")
        base = Step("2021-01",1000,1000)
        for bad in (replace(base,month="2020-12"), replace(base,month="2021-02"), replace(base,symbol="MARKET")):
            with self.assertRaises(ValueError):
                advance(start,bad)

    def test_replay_does_not_read_future_steps(self):
        start = initial("2020-12")
        first = list(instructions(["2021-01","2021-02"]))

        def next_future():
            raise AssertionError("Прочитана будущая инструкция")
            yield

        protected = replay(start,chain(first,next_future()),limit=2)
        self.assertEqual(protected,replay(start,first))
        self.assertEqual(protected,replay(start,[*first,Step("2021-03",None,None)],limit=2))


class OutputTest(unittest.TestCase):
    def test_output_shapes_and_quantified_reset_loss(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work)/"result"
            run.run(ROOT,output)
            def rows(name):
                with (output/name).open(encoding="utf-8",newline="") as stream:
                    return list(csv.DictReader(stream))
            windows, months, ledger, yearly = (rows(name) for name in ("windows.csv","months.csv","ledger.csv","yearly.csv"))
            summary = json.loads((output/"summary.json").read_text(encoding="utf-8"))
        self.assertEqual((len(windows),len(months),len(ledger),len(yearly)),(4,600,1800,150))
        self.assertEqual(list(windows[0])[:5],["years","required","first_month","last_month","market_status"])
        self.assertEqual([r["synthetic_months"] for r in windows],["300","420","480","600"])
        self.assertTrue(all(r["market_status"]=="UNKNOWN" for r in windows))
        self.assertEqual(summary["market"]["status"],"STOP")
        self.assertEqual(summary["path_totals"]["complete_entry_gap"],5)
        self.assertEqual(summary["probes"]["missing_due"]["status"],"UNKNOWN")
        self.assertEqual(summary["probes"]["same_month_sale"]["status"],"STOP")
        self.assertEqual((yearly[-1]["nav_micro"],yearly[-1]["cash_only_nav_micro"],yearly[-1]["lost_nav_micro"]),
                         ("101970000000","71843820000","30126180000"))
        self.assertEqual(ledger[-1]["month"],"2021-12")


if __name__ == "__main__":
    unittest.main()
