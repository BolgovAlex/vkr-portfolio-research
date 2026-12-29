"""Авторские проверки изоляции, независимых денежных фаз и автономной выдачи"""

import csv
from dataclasses import replace
from html.parser import HTMLParser
from itertools import chain
import json
from pathlib import Path
import tempfile
import unittest

import run
from account import SYMBOLS, USD, Claim, Instruction, Position, State, advance, checkpoint, initial, prescribed, replay, restore
from adapter import after_index, after_metrics, as_of, for_orders, frozen_views
from reuse_r101 import add_month


ROOT = Path(__file__).resolve().parents[5]
DATE = "2020-01-31"
FUTURE = "2020-02-28"


def signal(series="A", day=DATE, **updates):
    values = dict(signal=day, series=series, spell="S"+series, history_close="253", history_adj="253",
                  history_bars="64", sources253="1", conflict="0", mom21_group="3",
                  mom252_group="4", vol63_group="2")
    return dict(values, **updates)


def after(series="A", **updates):
    return dict(dict(signal=DATE, series=series, next_session="2020-02-03", month_end=FUTURE,
                     close_next="1", close_end="1", adj_end="1", same_source_end="1", member_end="1"), **updates)


class AdapterTest(unittest.TestCase):
    def test_strict_current_date_and_isolation_from_future(self):
        class Future(dict):
            def __getitem__(self, key):
                if key != "signal":
                    raise AssertionError("Преждевременное чтение будущего ряда")
                return super().__getitem__(key)
        current = [signal(), signal("B", history_adj="252")]
        mutated = chain(current, [Future(signal=FUTURE), Future(signal=FUTURE)])
        view = as_of(DATE, current, 2)
        self.assertEqual(as_of(DATE, mutated, 2), view)
        self.assertEqual([k.p_status for k in view.keys], ["P", "INSUFFICIENT_HISTORY"])
        self.assertEqual(for_orders(view), ())
        self.assertEqual(as_of("2020-01-30", current).status, "UNKNOWN")

    def test_empty_fields_and_conflict_stop_trade_gate(self):
        keys = as_of(DATE, [signal(history_adj="", mom252_group=""), signal("B", conflict="1"),
                            signal("C", sources253="2")]).keys
        self.assertEqual((keys[0].p_status, keys[0].mom252_group), ("UNKNOWN", None))
        self.assertEqual(keys[1].p_status, "STOP")
        self.assertIn("SOURCE_CONFLICT", keys[1].reasons)
        self.assertEqual(keys[2].p_status, "P")
        self.assertIn("MULTIPLE_SOURCES", keys[2].reasons)
        self.assertTrue(all(not key.order_allowed for key in keys))

    def test_duplicate_and_absent_snapshot(self):
        self.assertEqual(as_of(DATE, [signal(), signal()]).reason, "DUPLICATE_SERIES")
        self.assertEqual(as_of(DATE, [], 7).status, "UNKNOWN")
        self.assertIsNone(as_of(DATE, [], 7).rows)
        self.assertEqual(as_of(DATE, [], 0).rows, 0)
        self.assertEqual(as_of(DATE, [signal()], 3).reason, "COUNT_UNCONFIRMED")

    def test_after_only_matches_frozen_keys_and_distinguishes_zero_from_missing(self):
        view = as_of(DATE, [signal(), signal("B"), signal("C"), signal("D",history_adj="252")])
        rows = [after(), after("B",close_next="0"), after("D",close_next="1")]
        groups, bad = after_index({DATE:view}, rows)
        result = after_metrics(view, groups[DATE], bad.get(DATE), FUTURE)
        self.assertEqual((result["confirmed_next"],result["unknown_next"],result["missing_next"]), (1,1,1))
        self.assertEqual(result["next_session"],"2020-02-03")
        self.assertEqual(result["after_status"],"UNKNOWN")
        changed = after_metrics(view, {"A":after(month_end="2020-01-31")}, None, FUTURE)
        self.assertEqual((changed["after_status"],changed["after_reason"]),("STOP","AFTER_DATE_CONFLICT"))
        _, bad = after_index({DATE:view}, [after(),after()])
        self.assertEqual(bad[DATE],"AFTER_DUPLICATE")
        self.assertEqual(view,as_of(DATE,[signal(),signal("B"),signal("C"),signal("D",history_adj="252")]))


class AccountTest(unittest.TestCase):
    def test_cash_clip_in_order_a_then_b_and_exact_boundary(self):
        instructions = {s:Instruction(2,p,p,p) for s,p in zip(SYMBOLS,(1000,2000),strict=True)}
        state=replace(initial("2020-06"),cash_micro=55*USD)
        _, row, orders = advance(state,"2020-07",instructions)
        self.assertEqual([o["submitted"] for o in orders],[2,1])
        self.assertEqual((orders[1]["allocation"],row["reserve_micro"],row["cash_micro"]),
                         ("CASH_CLIPPED",40_012_000,14_988_000))
        _, exact, both=advance(replace(state,cash_micro=60_018_000),"2020-07",instructions)
        self.assertEqual(([o["submitted"] for o in both],exact["cash_micro"]),([2,2],0))
        _, _, below=advance(replace(state,cash_micro=60_017_999),"2020-07",instructions)
        self.assertEqual([o["submitted"] for o in below],[2,1])

    def test_price_refusal_does_not_change_the_other_signal_reserve(self):
        state=replace(initial("2020-06"),cash_micro=25*USD)
        source={"TEST_A":Instruction(1,1000,1000,1000),"TEST_B":Instruction(1,2000,2000,2000)}
        _, _, ok = advance(state,"2020-07",source)
        source["TEST_A"]=replace(source["TEST_A"],execution_cents=1001)
        _, row, stopped=advance(state,"2020-07",source)
        self.assertEqual(stopped[0]["execution"],"LIMIT_REJECTED")
        self.assertEqual(ok[1],stopped[1])
        self.assertEqual(row["cash_micro"],25*USD)
        self.assertEqual(row["status"],"STOP")

    def test_sale_at_limit_pays_only_next_month_and_old_stock_gets_rights(self):
        state=State("2020-06",0,(Position("TEST_A",10,1000),Position("TEST_B",0,2000)))
        sell={"TEST_A":Instruction(0,1000,1000,1000,250_000),"TEST_B":Instruction(1,2000,2000,2000)}
        only_sale, row, orders=advance(state,"2020-07",sell)
        self.assertEqual((orders[0]["filled"],orders[1]["allocation"]),(-10,"NO_RESERVE"))
        self.assertEqual((row["cash_micro"],row["sales_micro"],row["rights_micro"]),(0,99_970_000,2_500_000))
        sell["TEST_A"]=replace(sell["TEST_A"],execution_cents=999)
        _, outside, detail=advance(state,"2020-07",sell)
        self.assertEqual((detail[0]["execution"],outside["TEST_A_closing"],outside["sales_micro"]),
                         ("LIMIT_REJECTED",10,0))
        buy={"TEST_A":Instruction(None,1000,1000,1000),"TEST_B":Instruction(1,2000,2000,2000)}
        new, opened, orders=advance(only_sale,"2020-08",buy)
        self.assertEqual((opened["opening_cash_micro"],orders[1]["filled"],new.cash_micro),
                         (102_470_000,1,82_464_000))

    def test_empty_price_and_empty_due_do_not_erase_other_postings(self):
        old=State("2019-06",0,(Position("TEST_A",10,1000),Position("TEST_B",0,2000)),
                  (Claim("TEST_A","SALE",10*USD,"2019-06",None),Claim("TEST_B","RIGHT",30*USD,"2019-06","2019-07")))
        moves={"TEST_A":Instruction(0,1000,None,None,250_000),"TEST_B":Instruction(1,2000,2000,2000)}
        after_state, day, orders=advance(old,"2019-07",moves)
        self.assertEqual((orders[0]["execution"],orders[1]["filled"],day["rights_paid_micro"],day["earned_micro"]),
                         ("PRICE_UNKNOWN",1,30*USD,2_500_000))
        self.assertEqual(day["status"],"UNKNOWN")
        self.assertIsNone(day["nav_micro"])
        self.assertEqual(day["sales_micro"],10*USD)
        self.assertEqual(after_state.cash_micro,9_994_000)

    def test_replay_roundtrip_at_december_and_no_future_read(self):
        months=[add_month("2020-01",i) for i in range(13)]
        start=initial("2019-12")
        whole, full, all_orders=replay(start,prescribed(months))
        state, rows, orders=replay(start,prescribed(months[:12]))
        saved=restore(json.loads(json.dumps(checkpoint(state))))
        self.assertEqual(saved,state)
        self.assertEqual({q.due for q in saved.claims},{"2021-01"})
        continued, rest, positions=replay(saved,prescribed(months[12:]))
        self.assertEqual((continued,rows+rest,orders+positions),(whole,full,all_orders))

        def future():
            raise AssertionError("Прочитана будущая учебная строка")
            yield

        self.assertEqual(replay(start,chain(prescribed(months[:12]),future()),12),(state,rows,orders))

    def test_skip_repetition_and_market_symbol_are_rejected(self):
        state=initial("2020-06")
        plans=dict.fromkeys(SYMBOLS,Instruction(None,1000,1000,1000))
        for month in ("2020-06","2020-08"):
            with self.assertRaises(ValueError):
                advance(state,month,plans)
        with self.assertRaises(ValueError):
            advance(state,"2020-07",dict(plans,REAL=Instruction(0,1000,1000,1000)))


class DemoParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_payload=False
        self.payload=[]
        self.remote=[]

    def handle_starttag(self, tag, attrs):
        values=dict(attrs)
        if tag=="script" and values.get("id")=="r102-data":
            self.in_payload=True
        self.remote.extend(values.get(key) for key in ("src","href") if key in values)

    def handle_endtag(self, tag):
        if tag=="script":
            self.in_payload=False

    def handle_data(self, data):
        if self.in_payload:
            self.payload.append(data)


class OutputTest(unittest.TestCase):
    def test_outputs_match_contract_and_demo_uses_only_test_data(self):
        with tempfile.TemporaryDirectory() as work:
            output=Path(work)/"out"
            run.run(ROOT,output)

            def read(name):
                with (output/name).open(encoding="utf-8",newline="") as stream:
                    return list(csv.DictReader(stream))

            months, windows, ledger, orders, snapshots=map(read,("months.csv","windows.csv","ledger.csv","orders.csv","snapshots.csv"))
            summary=json.loads((output/"summary.json").read_text(encoding="utf-8"))
            saved=json.loads((output/"checkpoint.json").read_text(encoding="utf-8"))
            page=DemoParser()
            page.feed((output/"demo.html").read_text(encoding="utf-8"))
        self.assertEqual((len(months),len(windows),len(ledger),len(orders),len(snapshots)),(300,4,300,150,1498))
        self.assertEqual(list(months[0])[:7],["month","return_month","rows","p_count","confirmed_next","unknown_next","blocked_for_orders"])
        self.assertEqual([r["reconstructed_months"] for r in windows],["300","311","311","311"])
        self.assertEqual([r["missing_reconstruction_months"] for r in windows],["0","109","169","289"])
        self.assertTrue(all(r["order_status"]=="STOP" and r["rows"]==r["blocked_for_orders"] for r in months))
        self.assertNotIn("next_session",snapshots[0])
        self.assertEqual((summary["aggregate"]["p_count"],summary["aggregate"]["confirmed_next"],
                          summary["aggregate"]["unknown_next"]),(106892,106891,1))
        self.assertEqual(summary["market"]["status"],"STOP")
        self.assertEqual(summary["market_performance"]["status"],"UNKNOWN")
        self.assertEqual(saved["month"],"2008-12")
        self.assertEqual([r["status"] for r in ledger],["OK"]*300)
        self.assertEqual((ledger[-1]["nav_micro"],ledger[-1]["cash_micro"],ledger[-1]["sales_micro"],
                          ledger[-1]["rights_micro"]),("101306700000","99083820000","399880000","23000000"))
        for r in ledger:
            self.assertEqual(int(r["nav_micro"])-int(r["prior_nav_micro"]),int(r["earned_micro"])-int(r["fees_micro"]))
        payload=json.loads("".join(page.payload))
        self.assertEqual(page.remote,[])
        self.assertEqual(payload["symbols"],list(SYMBOLS))
        self.assertEqual({o["symbol"] for o in payload["orders"]},set(SYMBOLS))
        self.assertEqual((len(payload["ledger"]),payload["ledger"][-1]["month"]),(300,"2021-12"))


if __name__ == "__main__":
    unittest.main()
