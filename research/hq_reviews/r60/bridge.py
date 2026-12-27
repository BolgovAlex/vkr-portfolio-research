"""Входы расчета по датам. Модуль не запускает команду решения"""
from collections import defaultdict
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "r59"
sys.path.insert(0, str(PREV))
import kit
from kit import u, c


def load(role, module="adapter"):
    name = "r59_" + role + "_" + module
    spec = spec_from_file_location(name, PREV / "results" / role / (module+".py"))
    mod = module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class Refusal(c.Stop):
    def __init__(self, answer):
        self.answer = deepcopy(answer)
        super().__init__(str(answer["issues"])[:400])


class Services(u.Services):
    def _invoke(self, request, success):
        if not success:
            return super()._invoke(request, False)
        fn = self.parts[self.owners[request["op"]]]
        return checked(fn, deepcopy(request))


def checked(fn, req, *args):
    original = deepcopy(req)
    ans = fn(req, *args)
    c.require(req == original, req["op"], "INPUT_CHANGED")
    if isinstance(ans, dict) and ans.get("status") in ("STOP","UNKNOWN") and ans.get("issues"):
        raise Refusal(ans)
    c.require(isinstance(ans, dict) and ans.get("status") == "OK", req["op"],
              req.get("model", ""), req.get("date", ""), str(ans.get("issues"))[:400]
              if isinstance(ans, dict) else "TYPE")
    return ans


def by_day(path):
    out = defaultdict(list)
    for row in c.read(u.R25 / path):
        out[row["signal"], row["date"]].append(row)
    return dict(out)


class Data:
    """Разные экземпляры для nominal и zero, без обмена состояниями"""
    def __init__(self, path):
        c.require(path in ("nominal", "zero"), "PATH")
        self.path = path
        self.src = u.Inputs()
        self.days = self.src.days
        self.grid = self.src.grid
        self.services = Services()
        self.action = load("sol_3").process
        self.price = load("sol_4").process
        a = Path("results/terra_a")
        b = Path("results/terra_b/final")
        self.closes = by_day(a/"closes.csv")
        self.execution = by_day(a/"execution.csv")
        self.coverage = by_day(b/"coverage.csv")
        self.events = by_day(b/"events.csv")
        self.settle = u.grouped(b/"settlements.csv", "sale_date")

    def query(self, op, signal, day, **fields):
        return dict(op=op, path=self.path, signal=signal, date=day,
                    universe=deepcopy(self.src.universe[signal]), **deepcopy(fields))

    def marks(self, signal):
        req = self.query("marks", signal, signal, marks=self.src.marks[signal])
        return checked(self.price, req)["marks"]

    def portfolio(self, account, targets=None):
        req = self.src.portfolio(account, targets)
        req["marks"] = self.marks(account["date"])
        return self.services.call(req)

    def inputs(self, account):
        signal, model = account["date"], account["model"]
        forecast = self.services.call(self.src.forecast(model, signal))
        return kit.stage(account, forecast, self.portfolio(account))

    def slices(self, signal, day):
        c.require(day in self.grid[signal][0], "SESSION", signal, day)
        key = (signal, day)
        income = self.query("actions", signal, day, coverage=self.coverage.get(key, []),
                            events=self.events.get(key, []))
        market = self.query("prices", signal, day, closes=self.closes.get(key, []),
                            execution=self.execution.get(key, []), settlement=self.settle.get(day, []))
        return checked(self.action, income)["actions"], checked(self.price, market)["prices"]

    def session(self, signal, day, account, orders):
        try:
            actions, prices = self.slices(signal, day)
            start = u.session(account["model"], day, signal, self.days, account)
            advance, income, market = self.services.step(start, orders, actions, prices)
        except Refusal as fault:
            return fault.answer
        return dict(status="OK", advance=advance, income=income, market=market)
