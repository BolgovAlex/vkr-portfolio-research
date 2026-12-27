"""В рабочем срезе доступны только запрошенные даты, без операций счета"""
from collections import defaultdict
from copy import deepcopy
import csv
from frames_common import HQ, pair, pair_key, b, require


def read(file):
    with (HQ/file).open(encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


def clipped(source, end, predicate, date_field="signal", extra=None):
    rows = {}
    for key, batch in source.items():
        if predicate(key) and batch[0][date_field] <= end:
            keep = [r for r in batch if not extra or extra(r)]
            if keep:
                require(all(row[date_field] <= end for row in keep),"LATE_SOURCE")
                rows[key] = keep
    return rows


class Tape:
    """Срез одной книги до границы испытания. Режим не передается решателю"""

    def __init__(self, mode, model, stage):
        require(mode in ("0","1","2") and model in ("H","B","M")
                and stage in ("prefix","year"),"SCOPE")
        limit = "2020-02-03" if stage=="prefix" else "2020-12-30"
        current = b.Data("nominal")
        self.days = current.days[:]
        self.mode = mode
        self.model = model
        self.grid = {key:dates for key,dates in current.grid.items() if key<limit}
        self.splits = {key:[d for d in dates if d<=limit] for key,(dates,_) in self.grid.items()}
        expected = 22 if stage=="prefix" else 252
        require([d for dates in self.splits.values() for d in dates]==self.days[:expected]
                and self.days[expected-1]==limit, "FRAME_DATES")
        self.limit = limit
        self.method = "boosted_market" if model=="B" else "history"
        self.src = {}
        for attr in ("universe","marks","intervals","forecasts"):
            extra = (lambda r: r["method"]==self.method) if attr=="forecasts" else None
            self.src[attr] = clipped(getattr(current.src,attr),limit,self.grid.__contains__,extra=extra)
            require(self.src[attr].keys()==self.grid.keys(),"SIGNAL_SCOPE/"+attr)
        self.daily = {}
        for attr in ("closes","execution","coverage","events"):
            valid = lambda key: key[0] in self.grid and key[1] in self.splits[key[0]]
            self.daily[attr] = clipped(getattr(current,attr),limit,valid,"date")
        self.settle = clipped(current.settle,limit,lambda key:key<=limit,"sale_date")
        self.pairs = {k:v for k,v in pair.assumptions().items() if k[1]<=limit}
        self.factors = {}
        for row in read("r71/factors/scale.csv"):
            if row["regime"]==mode and row["date"]<=limit:
                require(row["date"] not in self.factors, "DUPLICATE_FACTOR")
                self.factors[row["date"]] = row["scale"]
        require(sorted(self.factors)==["2019-12-31"]+self.days[:expected],"SCALE_DATES")
        self.prices = defaultdict(dict)
        for row in read("r72/prices/prices.csv"):
            phase,signal,day,sid = pair_key(row)
            if day<=limit:
                dest = self.prices[signal,day]
                require((phase,sid) not in dest,"DUPLICATE_PROJECTION")
                dest[phase,sid] = row
        require(all(k in self.grid and (d==k or d in self.splits[k]) for k,d in self.prices),
                "PROJECTION_RANGE")
        require(len(self.prices)==expected+len(self.grid),"PROJECTION_DAYS")

    def frame(self, signal, day):
        require(signal in self.grid and (day==signal or day in self.splits[signal]),"OUT_OF_SCOPE")
        key = signal,day
        item = object.__new__(b.Data)
        item.path = "nominal"
        item.src = object.__new__(b.u.Inputs)
        for attr,rows in self.src.items():
            batch = {signal:deepcopy(rows[signal])} if attr=="universe" or day==signal else {}
            setattr(item.src,attr,batch)
        item.days = self.days[:]
        item.grid = {signal:deepcopy(self.grid[signal])}
        item.action = b.load("sol_3").process
        item.price = b.load("sol_4").process
        item.services = b.Services()
        for attr,rows in self.daily.items():
            subset = {key:deepcopy(rows[key])} if key in rows and day!=signal else {}
            setattr(item,attr,subset)
        item.settle = {day:deepcopy(self.settle[day])} if day in self.settle and day!=signal else {}
        require(key in self.prices, "MISSING_FRAME")
        return (item, (self.mode,self.factors[day]),deepcopy(self.prices[key]),deepcopy(self.pairs.get(key)))
