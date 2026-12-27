"""Испытание двух контролей на вымышленных ценах и календаре разработки"""
from copy import deepcopy
import csv
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
START = "2019-12-31"
IDS = [f"SYN.{i:03d}" for i in range(17)]


def kernel(role):
    """Отдельный экземпляр прежнего обработчика, изменены лишь допустимые буквы счета"""
    if role not in ("sol_2", "sol_3", "sol_4"):
        raise ValueError(role)
    name = "r64_control_" + role
    spec = spec_from_file_location(name, HQ / "r58/results" / role / "adapter.py")
    mod = module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    assert mod.MODELS == ("H", "B", "M")
    mod.MODELS = ("E", "C")
    return mod.process


def windows():
    grid = {}
    with (HQ / "r25/inputs/sessions.csv").open(newline="") as src:
        for row in csv.DictReader(src):
            grid.setdefault(row["signal"], []).append(row["date"])
    return [dict(signal=s, days=days) for s, days in grid.items()]


class Example:
    """Состав меняется при каждом сигнале. Последняя выплата выходит за окно"""

    def __init__(self):
        self.windows = windows()
        self.days = [d for w in self.windows for d in w["days"]]
        self.signals = [w["signal"] for w in self.windows]
        assert len(self.days) == 252 and len(self.signals) == 12

    def price(self, sid, date):
        t = 0 if date == START else self.days.index(date) + 1
        i = IDS.index(sid)
        return 6000 + 300 * i + ((i % 5) - 2) * t + (t % 9) * (i + 1)

    def universe(self, signal):
        n = self.signals.index(signal)
        active = IDS[:15] + [IDS[15 + n % 2]]
        return [dict(signal=signal, security_id=i, active=str(int(i in active)),
                     ordinal=str(active.index(i) + 1) if i in active else "") for i in IDS]

    def at_signal(self, signal):
        names = self.universe(signal)
        return dict(universe=names, marks_cents={i: self.price(i, signal) for i in IDS})

    def session(self, signal, day):
        n = self.signals.index(signal)
        assert day in self.windows[n]["days"]
        i = self.days.index(day)
        first = day == self.windows[n]["days"][0]
        events, coverage, closes = [], [], []
        for sid in IDS:
            meta = dict(date=day, signal=signal, security_id=sid)
            # Право при продаже и второе право в конце каждого окна
            pay = None
            if first and n > 0 and sid == IDS[15 + (n-1) % 2]:
                pay = self.days[i+2]
            if day == self.windows[n]["days"][-1] and sid == IDS[0]:
                pay = self.days[i+1] if i+1 < len(self.days) else "2021-01-08"
            if pay:
                events.append(dict(**meta, event_type="dividends", cash_failure="False", basis_failure="False",
                                   cash_per_share_usd="0.50", scheduled_date=pay, usability="CONDITIONAL",
                                   source_status="cash_amount_and_payable_supported"))
            coverage.append(dict(**meta, event_rows=str(int(bool(pay))),
                                 source_observation="REPORTED" if pay else "NO_SOURCE_ROW"))
            p = self.price(sid, day)
            quote = f"{p//100}.{p%100:02d}"
            closes.append(dict(**meta, source_rows="1", source_status="conditional_nominal_vendor_close",
                               source_close_usd=quote, share_factor_from_anchor="1.0", cash_failure="false",
                               basis_failure="false", unit="USD", unit_evidence="nominal_close_candidate_usd",
                               admissible="OK", admissible_close_usd=quote, reason=""))
        settle = [dict(sale_date=day, settlement_t_plus_2=self.days[i+2],
                       first_open_strictly_after=self.days[i+3])] if first else []
        return (dict(universe=self.universe(signal), coverage=coverage, events=events),
                dict(closes=closes, execution=deepcopy(closes) if first else [], settlement=settle))
