from copy import deepcopy

import adapter


SLICE_FAULTS = {
    "missing_event": ("events", "missing"),
    "missing_price": ("closes", "missing"),
    "duplicate_event": ("events", "duplicate"),
    "duplicate_price": ("closes", "duplicate"),
    "event_key_conflict": ("events", "signal"),
    "price_key_conflict": ("closes", "date"),
}
SOURCE_PRICE_ABSENCE = {
    "source_price_missing": {},
    "source_price_empty": {"source_close_usd": ""},
    "source_price_none": {"source_close_usd": None},
    "source_price_unknown": {"source_close_usd": "UNKNOWN"},
}
SOURCE_PRICE_FAULTS = {
    **SOURCE_PRICE_ABSENCE,
    "source_price_changed": {"source_close_usd": "63.06"},
    "source_price_missing_other_conflict": {"reason": "измененная строка"},
}


def local_prepare(data, pair, quantity, bucket, source):
    """Локальная реализация интерфейса соседнего модуля для вымышленного примера"""
    accepted = deepcopy(data)
    if quantity:
        items = [row for row in accepted[bucket] if row["security_id"] == pair["security_id"]]
        assert items == [pair["original"][source]]
        items[0].update(deepcopy(pair["changes"][source]))
    return {"status": "OK", "data": accepted, "date": pair["date"], "security_id": pair["security_id"],
            "quantity": quantity, "applied": bool(quantity)}


class Fixture:
    def __init__(self, model, baseline=False, fault=None, prefix=None):
        source = adapter.case()
        self.example = source.practice.Example() if baseline else source.Example()
        self.windows = deepcopy(self.example.windows if prefix is None else prefix)
        self.first = "2020-01-08"
        self.future = "2020-06-08"
        self.model, self.baseline, self.fault = model, baseline, fault
        self.cut = self.windows[-1]["days"][-1]
        self.rows, self.calls = [], []
        self.last = self.saved_signal = None
        self.handlers = {name: adapter.pinned(name) for name in adapter.ROLE_SOURCE}

    def call(self, kind, day):
        assert day <= self.cut
        self.calls.append([kind, day])

    def save(self, row):
        if self.fault == "save_error" and row["date"] == self.first and row["kind"] == "session":
            raise OSError("журнал недоступен")
        self.rows.append(deepcopy(row))
        if row["kind"] == "decision":
            self.saved_signal = row["signal"]
        if row["kind"] == "session":
            self.last = deepcopy(row["response"]["advance"]["account"])

    def at_signal(self, signal):
        self.call("at_signal", signal)
        return self.example.at_signal(signal)

    def at_session(self, signal, day):
        self.call("inputs", day)
        assert self.saved_signal == signal
        if self.baseline:
            return self.example.session(signal, day)
        actions, prices, pair = self.example.inputs(signal, day)
        if self.fault == "future_price" and day == self.future:
            quote = next(r for r in prices["closes"] if r["security_id"] == "SYN.000")
            value = self.example.price("SYN.000", day) + 1
            quote["source_close_usd"] = quote["admissible_close_usd"] = f"{value // 100}.{value % 100:02d}"
        if day == self.first:
            if self.fault == "drop_pair":
                return (*self.example.session(signal, day), None)
            if self.fault == "change_pair":
                pair["changes"]["event"]["scheduled_date"] = "2020-01-16"
            if self.fault == "change_original":
                actions["events"][0]["source_status"] = "измененная строка"
            if self.fault in SLICE_FAULTS:
                bucket, change = SLICE_FAULTS[self.fault]
                rows = (actions if bucket == "events" else prices)[bucket]
                i = next(i for i, row in enumerate(rows) if row["security_id"] == pair["security_id"])
                if change == "missing":
                    rows.pop(i)
                elif change == "duplicate":
                    rows.append(deepcopy(rows[i]))
                else:
                    rows[i][change] = "2020-01-09"
            if self.fault in SOURCE_PRICE_FAULTS:
                row = next(r for r in prices["closes"] if r["security_id"] == pair["security_id"])
                row.pop("source_close_usd")
                row.update(SOURCE_PRICE_FAULTS[self.fault])
        return actions, prices, pair

    def check_account(self, request):
        assert request["model"] == request["account"]["model"] == self.model
        if self.last is not None:
            assert request["account"] == self.last

    def decision(self, request):
        self.call("decision", request["signal"])
        self.check_account(request)
        assert request.keys() == {"op", "model", "signal", "account", "universe", "marks_cents"}
        return self.handlers["decision"](request)

    def rights(self, request):
        self.call("rights", request["date"])
        self.check_account(request)
        assert request.keys() == {"op", "model", "signal", "date", "days", "account", "universe", "coverage", "events"}
        assert request["days"] == self.example.days
        return self.handlers["rights"](request)

    def close(self, request):
        self.call("close", request["date"])
        self.check_account(request)
        assert request.keys() == {"op", "model", "signal", "date", "days", "account", "orders", "closes", "execution", "settlement"}
        assert request["days"] == self.example.days
        return self.handlers["close"](request)

    def prepare_actions(self, data, pair, quantity):
        self.call("prepare_actions", pair["date"])
        if self.fault == "decline_actions" and pair["date"] == self.first:
            return adapter.base().refusal("UNKNOWN", "joint/2020-01-08/event", "Нет согласованной ставки")
        return local_prepare(data, pair, quantity, "events", "event")

    def prepare_prices(self, data, pair, quantity):
        self.call("prepare_prices", pair["date"])
        result = local_prepare(data, pair, quantity, "closes", "close")
        if pair["date"] == self.first:
            if self.fault == "confirm_quantity":
                result["quantity"] += 1
            if self.fault == "mutate_preparation":
                pair["changes"]["close"]["admissible_close_usd"] = "1.00"
            if self.fault == "extra_change":
                result["data"]["closes"][-1]["unit"] = "EUR"
            if self.fault == "decline_prices":
                return adapter.base().refusal("UNKNOWN", "joint/2020-01-08/close", "Нет согласованной цены")
        return result

    def run(self):
        common = (self.model, self.windows, self.at_signal, self.at_session, self.decision, self.rights, self.close)
        if self.baseline:
            return {**adapter.base().drive(*common, self.save), "dependencies": []}
        return adapter.drive(*common, self.prepare_actions, self.prepare_prices, self.save)


def execute(model, **kwargs):
    fixture = Fixture(model, **kwargs)
    return fixture.run(), fixture


def session(rows, day):
    return next(row for row in rows if row["kind"] == "session" and row["date"] == day)


def decision(rows, day):
    return next(row for row in rows if row["kind"] == "decision" and row["date"] == day)
