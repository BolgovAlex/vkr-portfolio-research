from copy import deepcopy
from functools import cache

import adapter


@cache
def fixture_manifest():
    source = adapter.legacy().case().Example()
    pins = {"status": "SYNTHETIC_ONLY", "signals": {}, "sessions": {}, "cases": deepcopy(source.cases)}
    for window in source.windows:
        s = window["signal"]
        pins["signals"][s] = adapter.digest(source.at_signal(s))
        for day in window["days"]:
            actions, prices, pair = source.inputs(s, day)
            pins["sessions"][day] = {"signal": s, "actions": adapter.digest(actions), "prices": adapter.digest(prices),
                                     "pair": adapter.digest(pair) if pair is not None else None}
    return pins


def local_prepare(data, pair, quantity, bucket, part):
    """Локальная замена будущей подготовки, только для вымышленного источника"""
    assert pair["scope"] == "SYNTHETIC_ONLY"
    out = deepcopy(data)
    if quantity:
        original, = [r for r in out[bucket] if r["security_id"] == pair["security_id"]]
        assert original == pair["original"][part]
        original.update(deepcopy(pair["changes"][part]))
    return {"status": "OK", "data": out, "date": pair["date"], "security_id": pair["security_id"],
            "quantity": quantity, "applied": bool(quantity)}


class Fixture:
    first = "2020-01-08"
    future = "2020-06-08"

    def __init__(self, model, fault=None):
        self.source = adapter.legacy().case().Example()
        self.pins = deepcopy(fixture_manifest())
        self.model, self.fault = model, fault
        self.rows, self.calls = [], []
        self.saved_signal = None
        self.saved_account = None
        self.handlers = {
            "decision": adapter.load("decision", "r67/results/sol_1/adapter.py").process,
            "rights": adapter.legacy().pinned("rights"),
            "close": adapter.legacy().pinned("close"),
        }

    def save(self, row):
        self.rows.append(deepcopy(row))
        if row["kind"] == "decision":
            self.saved_signal = row["signal"]
        if row["kind"] == "session":
            self.saved_account = deepcopy(row["response"]["advance"]["account"])

    def at_signal(self, signal):
        self.calls.append(["at_signal", signal])
        values = self.source.at_signal(signal)
        if self.fault == "changed_mark" and signal == "2020-01-31":
            values["marks_cents"]["SYN.000"] += 1
        return values

    def inputs(self, signal, day):
        self.calls.append(["inputs", day])
        assert self.saved_signal == signal
        actions, prices, pair = self.source.inputs(signal, day)
        if self.fault == "future_price" and day == self.future:
            row = next(r for r in prices["closes"] if r["security_id"] == "SYN.000")
            p = self.source.price("SYN.000", day) + 1
            row["source_close_usd"] = row["admissible_close_usd"] = f"{p // 100}.{p % 100:02d}"
        if self.fault == "extra_pair" and day == "2020-01-07":
            pair = deepcopy(self.source.cases[self.first])
        if day == self.first:
            if self.fault == "missing_pair":
                return (*self.source.session(signal, day), None)
            if self.fault == "missing_original":
                prices["closes"] = [r for r in prices["closes"] if r["security_id"] != pair["security_id"]]
        return actions, prices, pair

    def handle(self, name, request):
        allowed = {
            "decision": {"op", "model", "signal", "account", "universe", "marks_cents"},
            "rights": {"op", "model", "signal", "date", "days", "account", "universe", "coverage", "events"},
            "close": {"op", "model", "signal", "date", "days", "account", "orders", "closes", "execution", "settlement"},
        }
        assert request.keys() == allowed[name]
        assert request["model"] == request["account"]["model"] == self.model
        if self.saved_account is not None:
            assert request["account"] == self.saved_account
        self.calls.append([name, request.get("date", request["signal"])])
        answer = self.handlers[name](request)
        if self.fault == "missing_initial_buys" and name == "decision" and request["signal"] == self.source.windows[0]["signal"]:
            return {**answer, "orders": [], "reserve_micro": 0}
        return answer

    def prepare_actions(self, data, pair, quantity):
        self.calls.append(["prepare_actions", pair["date"]])
        return local_prepare(data, pair, quantity, "events", "event")

    def prepare_prices(self, data, pair, quantity):
        self.calls.append(["prepare_prices", pair["date"]])
        if self.fault == "declined_price" and pair["date"] == self.first:
            return adapter.bridge().refusal("UNKNOWN", "synthetic/close", "Не подтверждена исходная цена")
        result = local_prepare(data, pair, quantity, "closes", "close")
        if self.fault == "changed_confirmation" and pair["date"] == self.first:
            result["quantity"] += 1
        return result

    def run(self):
        return adapter._drive_bound(self.pins, self.model, self.source.windows, self.at_signal, self.inputs,
                                    lambda r: self.handle("decision", r), lambda r: self.handle("rights", r),
                                    lambda r: self.handle("close", r), self.prepare_actions, self.prepare_prices, self.save)


def execute(model, fault=None):
    trial = Fixture(model, fault)
    return trial.run(), trial


def session(rows, day):
    return next(row for row in rows if row["kind"] == "session" and row["date"] == day)


def relabel_cash_as_e(value):
    if isinstance(value, dict):
        return {key: "E" if key == "model" and item == "C" else relabel_cash_as_e(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [relabel_cash_as_e(item) for item in value]
    return value


def reseal(rows):
    """Готовит отрицательные вымышленные примеры с согласованной цепочкой записей"""
    walker = adapter.bridge().walker()
    copied = deepcopy(rows)
    tip = walker.GENESIS
    for i, row in enumerate(copied, 1):
        row.pop("sha256", None)
        row.update(sequence=i, previous_sha256=tip)
        tip = walker.digest(row)
        row["sha256"] = tip
    return copied, tip
