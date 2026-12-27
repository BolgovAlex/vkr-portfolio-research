from copy import deepcopy

import adapter


SCOPE = "SYNTHETIC_ONLY"
EXTRA_SESSIONS = 63
PROFILES = {"standard": 0, "delayed": EXTRA_SESSIONS}


def pinned_decision(request):
    """Локальный стык с принятой функцией decide для искусственного опыта"""
    signal = request["signal"]
    universe = request["universe"]
    if any(row["signal"] != signal for row in universe):
        return adapter.refusal("STOP", signal + "/universe", "Состав другого сигнала")
    active = [r["security_id"] for r in sorted((row for row in universe if row["active"] == "1"),
                                              key=lambda row: int(row["ordinal"]))]
    names = set(active) | request["account"]["stock"].keys()
    marks = {i: p for i, p in request["marks_cents"].items() if i in names}
    solver = adapter.load("r63_decide", adapter.HQ / "r63/results/sol_1/adapter.py")
    return solver.decide({"model": request["model"], "signal": signal, "account": request["account"],
                          "active": active, "marks_cents": marks})


def replace_quote(prices, security, cents):
    value = f"{cents // 100}.{cents % 100:02d}"
    for group in ("closes", "execution"):
        for row in prices[group]:
            if row["security_id"] == security:
                row["source_close_usd"] = row["admissible_close_usd"] = value


class Fixture:
    def __init__(self, model, profile="standard", fault=None, foreign_account=None):
        self.model, self.profile, self.fault = model, profile, fault
        self.example = adapter.practice().Example()
        self.days = self.example.days
        self.second = self.example.windows[1]["signal"]
        self.sale_day = self.example.windows[1]["days"][0]
        self.extra = PROFILES[profile]
        self.guard_end = None
        self.foreign_account = foreign_account
        self.log, self.calls = [], []
        self.saved_signal = None
        self.own = None
        self.rights_kernel = adapter.practice().kernel("sol_3")
        self.close_kernel = adapter.practice().kernel("sol_4")

    def touch(self, stage, when):
        assert self.guard_end is None or when <= self.guard_end, (stage, when)
        self.calls.append((stage, when))

    def save(self, row):
        self.log.append(row)
        if row["kind"] == "decision":
            self.saved_signal = row["signal"]
        if row["kind"] == "session":
            self.own = deepcopy(row["response"]["advance"]["account"])

    def at_signal(self, signal):
        self.touch("at_signal", signal)
        fields = self.example.at_signal(signal)
        if signal == self.second and self.fault == "missing_mark":
            fields["marks_cents"].pop("SYN.015")
        return fields

    def session(self, signal, when):
        self.touch("session", when)
        assert signal == self.saved_signal
        actions, prices = self.example.session(signal, when)
        if self.extra and prices["settlement"]:
            for row in prices["settlement"]:
                i = self.days.index(row["first_open_strictly_after"]) + self.extra
                row["first_open_strictly_after"] = self.days[i] if i < len(self.days) else "UNKNOWN"
        if self.fault == "source_release" and when == self.sale_day:
            prices["settlement"][0]["first_open_strictly_after"] = self.days[self.days.index(when) + 4]
        if self.fault == "mandatory_exit" and when == self.sale_day:
            quote = self.example.price("SYN.015", signal)
            replace_quote(prices, "SYN.015", (95 * quote + 99) // 100 - 1)
        if self.fault == "future_price" and when == self.example.windows[4]["days"][0]:
            replace_quote(prices, "SYN.000", self.example.price("SYN.000", when) + 1)
        return actions, prices

    def check_account(self, request):
        assert request["model"] == request["account"]["model"] == self.model
        if self.own is not None:
            assert request["account"] == self.own

    def decision(self, request):
        self.touch("decision", request["signal"])
        self.check_account(request)
        assert set(request) == {"op", "model", "signal", "account", "universe", "marks_cents"}
        if self.foreign_account is not None and request["signal"] == self.second:
            request["account"] = deepcopy(self.foreign_account)
        return pinned_decision(request)

    def rights(self, request):
        self.touch("rights", request["date"])
        self.check_account(request)
        assert set(request) == {"op", "model", "signal", "date", "days", "account", "universe", "coverage", "events"}
        assert request["days"] == self.days
        answer = self.rights_kernel(request)
        if self.fault == "double_payment" and request["date"] == self.sale_day:
            assert answer["status"] == "OK" and answer["paid"] and answer["paid_micro"] > 0
            answer["paid"].append(deepcopy(answer["paid"][0]))
            answer["paid_micro"] += answer["paid"][0]["amount_micro"]
        return answer

    def close(self, request):
        day = request["date"]
        self.touch("close", day)
        self.check_account(request)
        assert set(request) == {"op", "model", "signal", "date", "days", "account", "orders",
                                "closes", "execution", "settlement"}
        assert request["days"] == self.days
        base = request
        supplied = request["settlement"]
        if self.extra and supplied:
            base = deepcopy(request)
            base["settlement"][0]["first_open_strictly_after"] = self.days[self.days.index(day) + 3]
        answer = self.close_kernel(base)
        if answer["status"] != "OK":
            return answer
        for fill in answer["fills"]:
            if fill["filled"] < 0 and self.extra:
                release = supplied[0]["first_open_strictly_after"]
                fill["release"] = None if release == "UNKNOWN" else release
            elif fill["filled"] < 0 and self.fault == "returned_release" and day == self.sale_day:
                fill["release"] = self.days[self.days.index(day) + 4]
        return answer


def execute(model, profile="standard", fault=None, prefix=None, foreign_account=None):
    fixture = Fixture(model, profile, fault, foreign_account)
    windows = deepcopy(fixture.example.windows if prefix is None else prefix)
    if prefix is not None:
        fixture.guard_end = windows[-1]["days"][-1]
    answer = adapter.drive(model, windows, fixture.at_signal, fixture.session, fixture.decision,
                           fixture.rights, fixture.close, fixture.save)
    checked = adapter.walker().verify_journal(model, windows, fixture.log, answer["journal_sha256"])
    assert checked["status"] == "OK" and checked["walk_status"] == answer["status"], checked
    assert all(checked[k] == answer[k] for k in ("account", "last_common", "decisions", "transitions"))
    return answer, fixture


def record(fixture, kind, when):
    return next(row for row in fixture.log if row["kind"] == kind and row["date"] == when)
