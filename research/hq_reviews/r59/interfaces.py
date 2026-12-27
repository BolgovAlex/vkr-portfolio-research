"""Стыки пяти частей, чтение строго датированных срезов"""
from collections import defaultdict
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
R58 = HQ / "r58"
R25 = HQ / "r25"
RESULTS = R58 / "results"
sys.path.insert(0, str(R58))
import common as c


def load(role):
    spec = spec_from_file_location("r58_"+role, RESULTS / role / "adapter.py")
    mod = module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.process


class Services:
    owners = dict(forecast="astra", prepare="sol_1", packet="sol_1",
                  advance="sol_2", rights="sol_3", close="sol_4")

    def __init__(self):
        self.parts = {k: load(k) for k in sorted(set(self.owners.values()))}

    def step(self, start, orders, actions, prices):
        """Собрать один день на одном счете, не принимая чужие ответы"""
        c.require(set(start) == {"model","date","signal","days","account"}, "START_FIELDS")
        c.require(set(actions) == {"universe","coverage","events"}, "ACTION_FIELDS")
        c.require(set(prices) == {"closes","execution","settlement"}, "PRICE_FIELDS")
        income = self.call(dict(**start, op="rights", **actions))
        market = self.call(dict(**start, op="close", orders=orders, **prices))
        req = dict(**start, op="advance", orders=orders, market=market, income=income)
        return self._invoke(req, True), income, market

    def call(self, request, success=True):
        c.require(request["op"] != "advance", "USE_STEP")
        return self._invoke(request, success)

    def _invoke(self, request, success):
        args = deepcopy(request)
        name = request["op"]
        response = self.parts[self.owners[name]](args)
        c.require(args == request, name, "CHANGED_INPUT")
        c.require(isinstance(response,dict), name, "TYPE")
        if success:
            c.require(response.get("status") == "OK", name, request["model"], request["date"],
                      str(response.get("issues"))[:400])
        else:
            c.require(response.get("status") in ("STOP", "UNKNOWN") and response.get("issues"),
                      name, "MISSED_ERROR")
        return response

    def examples(self):
        for role in self.parts:
            obj = json.loads((RESULTS / role / "output/example.json").read_text())
            req, expected = obj["request"], obj["response"]
            c.require(self.owners[req["op"]] == role, role, "ROUTING")
            observed = self._invoke(req, True)
            c.require(observed == expected, role, "EXAMPLE")


def grouped(path, key="signal"):
    index = defaultdict(list)
    for row in c.read(R25 / path):
        index[row[key]].append(row)
    return dict(index)


class Inputs:
    """Срезы для тестирования сборки. Обращение по одной дате и одному методу"""
    def __init__(self):
        self.grid = c.calendar()
        self.days = [d for days, _ in self.grid.values() for d in days]
        self.universe = grouped("inputs/universe.csv")
        self.marks = grouped("results/sol_1/output/marks.csv")
        self.intervals = grouped("results/astra/intervals.csv")
        self.forecasts = grouped("results/astra/forecasts.csv")

    def forecast(self, book, signal):
        method = "boosted_market" if book == "B" else "history"
        return dict(op="forecast", model=book, date=signal, universe=self.universe[signal],
                    intervals=self.intervals[signal],
                    forecasts=[r for r in self.forecasts[signal] if r["method"] == method])

    def portfolio(self, account, targets=None):
        signal = account["date"]
        request = dict(op="prepare", model=account["model"], date=signal, universe=self.universe[signal],
                       account=account, marks=self.marks[signal])
        if targets is not None:
            request.update(op="packet", targets=targets)
        return request


def session(book, day, signal, days, account):
    return dict(model=book, date=day, signal=signal, days=days, account=account)


def march_start(model):
    a = c.initial()[model]
    rights = [dict(security_id=i, origin=o, planned=p, amount_micro=v)
              for (i,o), (p,v) in sorted(a["dues"].items())]
    return dict(model=model, date=c.SIGNAL, cash_micro=a["cash"], unsettled=[], stock=a["stock"],
                marks_cents=a["marks"], nav_micro=a["nav"], rights=rights)


def march_end(model):
    return json.loads((R58 / "inputs/annual" / (model + ".json")).read_text())
