"""Авторские проверки общего стыка, причин недопуска и автономного экрана"""

import csv
from dataclasses import replace
from html.parser import HTMLParser
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

import run
from account import load_state, save_state, step
from availability import Calendar, History, Snapshot, calendar_schedule, completed_history, readiness, shift, snapshots
from examples import exact_stubs, inputs, simulate, stub_result


ROOT = Path(__file__).resolve().parents[5]
PACKAGE = ROOT / "research/hq_reviews/r103"


class AccountTest(unittest.TestCase):
    def setUp(self):
        self.signal,self.later=inputs(PACKAGE/"shared","2021-01")
        self.state=dict(cash=17_000_000,sale=59_982_000,right=1_300_000,old=(4,0))
        self.result=stub_result((1,0),(1,0),10_013_003,10_013_003,fee=3_003)

    def test_importlib_uses_no_role_path_or_data_on_import(self):
        module_file=Path(__file__).with_name("account.py")
        spec=importlib.util.spec_from_file_location("independent_r103_account",module_file)
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        got,_=module.step(self.state,self.signal,self.later,"H",*exact_stubs((5,0),0,self.result,{}))
        self.assertEqual(got["old"],(5,0))

    def test_target_runs_before_even_reading_later_keys(self):
        calls={}

        class Guarded(dict):
            def keys(self):
                if "target" not in calls:
                    raise AssertionError("Сведения исполнения прочитаны до цели")
                return super().keys()

        _, d=step(self.state,self.signal,Guarded(self.later),"H",*exact_stubs((5,0),0,self.result,calls))
        self.assertEqual(calls["target"],[118_282_000,(4,0),"UD"])
        self.assertEqual((d["nav_before"],d["opening"],d["nav_after"]),(118_282_000,78_282_000,118_268_997))

    def test_cross_year_and_later_changed_stubs(self):
        serialized, evidence=simulate(PACKAGE/"shared")
        state=load_state(serialized)
        self.assertEqual(state,dict(old=(4,0),cash=17_000_000,sale=59_982_000,right=1_300_000))
        h_trace=evidence["call_trace"]["january_h"]
        b_trace=evidence["call_trace"]["january_b"]
        self.assertEqual(evidence["call_trace"]["december"]["accrue"],[(4,3),(250_000,100_000)])
        self.assertEqual(evidence["call_trace"]["december"]["fill"][2],17_000_000)
        self.assertEqual(h_trace["target"],evidence["call_trace"]["january_h_changed"]["target"])
        self.assertEqual(h_trace["target"][:2],b_trace["target"][:2])
        self.assertEqual((h_trace["target"][2],b_trace["target"][2]),("UD","DU"))
        self.assertEqual(evidence["changed_price"]["filled"],(0,0))
        self.assertEqual(evidence["checkpoint_replay"],"PASS")

    def test_strict_dicts_tuple_bool_none_and_no_state_mutation(self):
        save=save_state(self.state)
        for state,later,message in (
            (dict(self.state,old=[4,0]),self.later,"STOP state/old"),
            (dict(self.state,cash=True),self.later,"STOP state/cash"),
            (dict(self.state,right=None),self.later,"UNKNOWN state/right"),
            (self.state,dict(self.later,price_a=None),"UNKNOWN later/price_a"),
            (self.state,dict(self.later,month="2021-02"),"STOP later/month"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError,message):
                step(state,self.signal,later,"H",*exact_stubs((5,0),0,self.result,{}))
        self.assertEqual(save_state(self.state),save)
        self.assertEqual(load_state(save),self.state)
        with self.assertRaisesRegex(ValueError,"UNKNOWN available"):
            step(self.state,self.signal,None,"H",None,None,None,None)

    def test_corrupted_stock_cash_reserve_and_opening_stop(self):
        saved=save_state(self.state)
        for result,reason in (
            (dict(self.result,filled=(2,0)),"STOP fill/filled/A"),
            (dict(self.result,paid=10_009_999),"STOP fill/paid"),
            (dict(self.result,reserve=100_000_000),"STOP fill/reserve"),
            (dict(self.result,paid=10_012_000,fee=2000),"STOP fill/fee"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                step(self.state,self.signal,self.later,"H",*exact_stubs((5,0),0,result,{}))
        target,accrue,_,fill=exact_stubs((5,0),0,self.result,{})
        with self.assertRaisesRegex(ValueError,"STOP available/conservation"):
            step(self.state,self.signal,self.later,"H",target,accrue,lambda c,s,r:c+s+r+r,fill)
        self.assertEqual(save_state(self.state),saved)


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        clock=[shift("2020-03",delta) for delta in range(-62,2)]
        self.source={m:Calendar(m+"-28",16,m+"-01",True) for m in clock}
        self.pairs={f"series{i}":f"spell{i}" for i in range(16)}
        self.frozen={v.signal:Snapshot(16,self.pairs,"OK",None,frozenset(self.pairs)) for v in self.source.values()}
        self.history={self.source[m].signal:History(self.source[shift(m,1)].signal,
                       frozenset(self.pairs.items()),"OK") for m in clock[:-1]}

    def test_h60_boundary_equality_and_unique_spell(self):
        current="2020-03-28"
        result=readiness(current,self.source,self.frozen,self.history)
        self.assertEqual((result["p"],result["h60"],result["ready_mask"]),(16,16,1))
        earlier="2020-01-28"
        changed=frozenset((series,"other" if series=="series0" else spell) for series,spell in self.pairs.items())
        lost=readiness(current,self.source,self.frozen,self.history|{earlier:replace(self.history[earlier],supported=changed)})
        self.assertEqual((lost["h60"],lost["ready_h60"]),(15,0))
        assert_equal=[("2020-03-28","END_NOT_BEFORE_SIGNAL"),("2020-03-29","END_NOT_BEFORE_SIGNAL")]
        for end, reason in assert_equal:
            future=readiness(current,self.source,self.frozen,self.history|{earlier:replace(self.history[earlier],month_end=end)})
            self.assertIsNone(future["h60"])
            self.assertEqual(future["reason_h60"],reason)
            self.assertEqual(future["p"],16)

    def test_missing_past_dates_are_unknown_and_mask_is_separate(self):
        old=self.frozen.copy()
        del old["2015-02-28"]
        r=readiness("2020-03-28",self.source,old,self.history)
        self.assertEqual((r["h60"],r["first_missing_history_month"],r["ready_p"]),(None,"2015-02",1))
        self.assertIsNone(r["ready_mask"])
        no_mask=self.source|{"2015-02":replace(self.source["2015-02"],full_mask=False)}
        out=readiness("2020-03-28",no_mask,old,self.history)
        self.assertEqual((out["ready_mask"],out["reason_mask"]),(0,"OUTSIDE_FULL_MASK"))

    def test_future_reader_only_reads_keys_and_calendar_projection_only_dates(self):
        class Future(dict):
            def __getitem__(self,key):
                if key!="signal":
                    raise AssertionError("Прочитано поле последующей строки")
                return super().__getitem__(key)
        archive={"2020-03":Calendar("2020-03-28",1,"2019-03-31",True),
                 "2020-04":Calendar("2020-04-28",None,"2019-04-30",True)}
        sample=dict(signal="2020-03-28",series="A",spell="S",history_adj="253",conflict="0")
        found=snapshots([sample,Future(signal="2020-04-28")],archive,"2020-03-28")
        self.assertEqual(found,snapshots([sample],archive,"2020-03-28"))
        self.assertEqual(completed_history([Future(signal="2020-03-28")],archive,found,"2020-03-28"),{})
        plan=dict(signal="2020-03-28",next_session="2020-04-01", month_end="2020-04-28")
        self.assertEqual(calendar_schedule([plan],archive),{"2020-03-28":("2020-04-01","2020-04-28")})

    def test_blank_and_duplicate_key_statuses(self):
        current="2020-03-28"
        catalog={"2020-03":Calendar(current,1,None,True)}
        sample=dict(signal=current,series="A",spell="S",history_adj="253",conflict="0")
        blank=snapshots([dict(sample,history_adj="")],catalog,current)
        self.assertEqual(blank[current].status,"UNKNOWN")
        self.assertIsNone(readiness(current,catalog,blank,{})["p"])
        duplicate=snapshots([sample,sample],catalog,current)
        self.assertEqual(duplicate[current].status,"STOP")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_payload=False
        self.payload=[]
        self.remote=[]

    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if tag=="script" and values.get("id")=="r103-data":
            self.in_payload=True
        self.remote.extend(values.get(key) for key in ("src","href") if key in values)

    def handle_endtag(self,tag):
        if tag=="script":
            self.in_payload=False

    def handle_data(self,data):
        if self.in_payload:
            self.payload.append(data)


class OutputTest(unittest.TestCase):
    def test_full_archive_and_offline_screen_no_extra_decision(self):
        with tempfile.TemporaryDirectory() as work:
            output=Path(work)/"result"
            run.run(ROOT,output)

            def csv_rows(name):
                with (output/name).open(encoding="utf-8",newline="") as stream:
                    return list(csv.DictReader(stream))

            months, windows, steps = map(csv_rows,("months.csv","windows.csv","steps.csv"))
            summary=json.loads((output/"summary.json").read_text(encoding="utf-8"))
            page=Page()
            page.feed((output/"demo.html").read_text(encoding="utf-8"))
        self.assertEqual((len(months),len(windows),len(steps)),(600,4,2))
        self.assertEqual(list(months[0])[:8],["signal","return_month","rows","p","h60","ready_p","ready_h60","ready_mask"])
        self.assertEqual((months[0]["h60"],months[0]["ready_h60"],months[0]["required_prices_from"]),("","","1965-12-01"))
        self.assertEqual((months[-1]["signal"],months[-1]["entry_date"],months[-1]["next_closing"],months[-1]["next_decision"]),
                         ("2021-11-30","2021-12-01","2021-12-31",""))
        self.assertEqual([r["ready_p_ready"] for r in windows],["300","420","480","600"])
        self.assertEqual([r["ready_h60_ready"] for r in windows],["300","420","480","562"])
        self.assertEqual([r["ready_mask_ready"] for r in windows],["300","311","311","311"])
        self.assertEqual(summary["nested_losses"]["history_fraction"],"38/289")
        self.assertEqual(summary["nested_losses"]["mask_fraction"],"251/289")
        self.assertEqual(summary["market"]["status"],"STOP")
        self.assertEqual(summary["market_years"]["status"],"UNKNOWN")
        self.assertEqual(page.remote,[])
        embedded=json.loads("".join(page.payload))
        self.assertEqual(set(embedded),{"months","windows","terminal"})
        self.assertEqual(len(embedded["months"]),600)
        self.assertFalse(any("nav_after" in row for row in embedded["months"]))


if __name__ == "__main__":
    unittest.main()
