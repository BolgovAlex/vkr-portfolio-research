"""Проверки на искусственных строках и ранее опубликованных датах сессий"""
from collections import defaultdict
from copy import deepcopy
import csv
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HQ = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(HQ/"r76/m04"))
import frames
from frames_common import b
from controller import Ledger, CALENDAR, groups
from trajectory import identity


def calendar_fixture():
    windows = defaultdict(list)
    with (HQ/"r71/layout/sessions.csv").open(newline="",encoding="utf-8") as file:
        for record in csv.DictReader(file):
            windows[record["signal"]].append(record["date"])
    return dict(windows)


def fake_data(windows, future):
    class Source:
        def __init__(self, path):
            if path!="nominal":
                raise ValueError(path)
            self.days = [day for group in windows.values() for day in group]
            self.grid = {key:(list(days),None) for key,days in windows.items()}
            self.src = SimpleNamespace()
            for field in ("universe","marks","intervals","forecasts"):
                target = {}
                for sig in windows:
                    methods = ("history","boosted_market") if field=="forecasts" else ("none",)
                    target[sig] = [dict(signal=sig,method=method,security_id="SYNTHETIC_01",
                                        value=future if sig>"2020-02-03" else sig) for method in methods]
                setattr(self.src,field,target)
            for field in ("closes","execution","coverage","events"):
                rows = {(k,d):[dict(signal=k,date=d,value=(future if d>"2020-02-03" else d))]
                        for k,days in windows.items() for d in days}
                setattr(self,field,rows)
            self.settle = {d:[dict(sale_date=d,release="2020-12-30")] for d in self.days}
    return Source


def prices(windows, mode, future):
    def read(name):
        if name=="r71/factors/scale.csv":
            for day in ["2019-12-31"]+[d for seq in windows.values() for d in seq]:
                yield dict(regime=mode,date=day,scale="1" if day<="2020-02-03" else future)
        elif name=="r72/prices/prices.csv":
            for signal,days in windows.items():
                for day in [signal]+days:
                    yield dict(phase="signal" if day==signal else "close",signal=signal,date=day,
                               security_id="SYNTHETIC_01",tag=future if day>"2020-02-03" else day)
        else:
            raise ValueError(name)
    return read


def frame_sample(model,mode,stage,future):
    windows = calendar_fixture()
    signals = list(windows)
    with (patch.object(b,"Data",fake_data(windows,future)),
          patch.object(frames,"read",prices(windows,mode,future)),
          patch.object(frames.pair,"assumptions",return_value={
              (signals[2],windows[signals[2]][0]):dict(tag=future)})):
        tape = frames.Tape(mode,model,stage)
        snapshots = []
        for i,k in enumerate(signals[:2]):
            data,scale,proj,pair = tape.frame(k,k)
            item = data.src.forecasts[k]
            method = "boosted_market" if model=="B" else "history"
            if (len(item)!=1 or item[0]["method"]!=method or data.closes or pair
                    or set(data.src.intervals)!={k}):
                raise ValueError("FORECAST_SCOPE")
            snapshots.append((vars(data.src),scale,proj,pair))
            for d in windows[k]:
                if d>"2020-02-03":
                    continue
                data,scale,proj,pair = tape.frame(k,d)
                if (data.src.marks or data.src.forecasts or pair or set(data.closes)!={(k,d)}
                        or data.settle[d][0]["release"]!="2020-12-30"):
                    raise ValueError("CLOSE_SCOPE")
                snapshots.append((vars(data.src),data.events,data.settle,scale,proj,pair))
        return snapshots,vars(tape)


class Dates(unittest.TestCase):
    def test_isolation(self):
        for model in "HBM":
            for mode in ("0","1","2"):
                before,short = frame_sample(model,mode,"prefix","FUTURE_1")
                self.assertEqual(len(before),24)
                self.assertNotIn("FUTURE_1",repr(short))
                self.assertEqual(len(short["splits"]),2)
                self.assertEqual(len(short["factors"]),23)
                self.assertFalse(short["pairs"])
                changed,altered = frame_sample(model,mode,"prefix","FUTURE_2")
                self.assertEqual(short,altered)
                self.assertEqual(before,changed)
                long,full = frame_sample(model,mode,"year","FUTURE_2")
                self.assertEqual(len(full["splits"]),12)
                self.assertEqual(before,long)
                self.assertIn("FUTURE_2",repr(full))

    def test_disjoint_budgets(self):
        ledger = Ledger()
        dropped = ("0","prefix","H")
        for group,rows in groups(CALENDAR.read_bytes()):
            ledger.skip()
            if group==dropped:
                ledger.abandon_path(group,"DEPENDENT_UNKNOWN")
            elif group not in ledger.lost:
                for r in rows:
                    self.assertIn(identity(r["model"],int(r["window"])),range(1,37))
                    ledger.reserve(r)
                    ledger.finish(r,"VERIFIED")
        ledger.close("DONE")
        self.assertEqual(sum(r["unused"] for r in ledger.totals().values()),14)
        self.assertEqual(len(ledger.entries),126)
        self.assertEqual(ledger.lost["0","year","H"],"PREFIX_INCOMPLETE")

    def test_close_global(self):
        ledger = Ledger()
        row = deepcopy(ledger.rows[0])
        ledger.reserve(row)
        ledger.finish(row,"GLOBAL_STOP")
        self.assertEqual(len(ledger.entries),126)
        self.assertEqual(sum(e["requested"] for e in ledger.entries),1)
        with self.assertRaises(ValueError):
            ledger.reserve(ledger.rows[1])


if __name__=="__main__":
    unittest.main()
