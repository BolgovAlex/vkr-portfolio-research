"""Фазы выбранного состава, сохраненные подачи и точная связь с исполнениями."""

import csv
import json
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from api import check, day, issue_id, nominal_pass, positive_usd, r80_price, s04_price
from sensitivity import Boundary, threshold

END = "2021-12-31"
AUGUST = (2021, "2021-08-31")
REPLACED = "AUG2021_REPLACED"
AUGUST_PRIOR = "AUG2021_PRIOR"


@dataclass(frozen=True)
class Order:
    year: int
    model: str
    signal: str
    execution: str
    issue: int
    active: bool
    cohort: str
    sent: int
    limit: Fraction
    signal_r80: Fraction | None
    signal_s04: Fraction | None
    r80_price: Fraction | None
    s04_price: Fraction | None
    r80_ok: bool | None
    s04_ok: bool | None
    fill_qty: int | None
    fill_price: Fraction | None
    boundary: Boundary | None

    @property
    def key(self):
        return self.year, self.execution, self.issue


def _read(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def _unique(rows, key, table):
    selected = {}
    for row in rows:
        identifier = key(row)
        if identifier in selected:
            raise ValueError(f"STOP повтор {table}: {identifier}")
        selected[identifier] = row
    return selected


def _date(value):
    result = day(value)
    if result > END:
        raise ValueError("STOP дата после допуска")
    return result


def _active_key(row):
    return int(row["year"]), _date(row["signal"]), issue_id(row)


def _mark_key(row):
    return issue_id(row), _date(row["date"])


def _fill_key(row):
    return int(row["year"]), row["model"], _date(row["date"]), issue_id(row)


def cohort(row):
    if row["replaced"] == "1":
        return REPLACED
    if _active_key(row)[:2] == AUGUST:
        return AUGUST_PRIOR
    return "REGULAR_ACTIVE" if row["active"] == "1" else "OTHER_PRIOR"


def _validated_active(rows):
    active = _unique(rows, _active_key, "active")
    groups = defaultdict(list)
    for (year, signal, _), row in active.items():
        if row["active"] not in ("0", "1") or _date(row["execution"]) <= signal:
            raise ValueError("STOP фаза active")
        if row["active"] == "1":
            expected = "1" if (year, signal) == AUGUST else "0"
            if row["replaced"] != expected:
                raise ValueError("STOP признак замены состава")
        elif any(row[field] for field in ("ordinal", "replaced", "signal_rows", "signal_status", "signal_reason", "signal_cents")):
            raise ValueError("STOP поля сигнала вне активного набора")
        groups[year, signal].append(row)
    calendar = defaultdict(set)
    execution_to_signal = {}
    for (year, signal), group in groups.items():
        execution = {row["execution"] for row in group}
        ordinals = [int(row["ordinal"]) for row in group if row["active"] == "1"]
        if len(execution) != 1 or sorted(ordinals) != list(range(1, 17)):
            raise ValueError("STOP состав или сессия сигнала")
        key = year, next(iter(execution))
        if execution_to_signal.setdefault(key, signal) != signal:
            raise ValueError("STOP два сигнала на одну сессию исполнения")
        calendar[year].add(signal)
    if set(calendar) != {2019, 2020, 2021} or any(len(signals) != 12 for signals in calendar.values()):
        raise ValueError("STOP сетка 12 сигналов на год")
    return active


def _coverage(active, marks):
    rows = []
    for (year, signal, issue), row in sorted(active.items()):
        execution = row["execution"]
        signal_mark = marks.get((issue, signal))
        execution_mark = marks.get((issue, execution))
        rows.append({
            "year": year, "signal": signal, "execution": execution, "issue": issue,
            "active": row["active"] == "1", "ordinal": row["ordinal"],
            "cohort": cohort(row), "r80_signal_usd": r80_price(row, "signal"),
            "s04_same_signal_date_usd": s04_price(signal_mark),
            "s04_same_signal_date_reason": signal_mark["reason"] if signal_mark else "NO_ROW_IN_PROJECTION",
            "r80_next_usd": r80_price(row, "close"), "s04_next_usd": s04_price(execution_mark),
            "s04_next_reason": execution_mark["reason"] if execution_mark else "NO_ROW_IN_PROJECTION",
            "s04_next_unit_break": execution_mark["first_unknown"] if execution_mark else "",
            "signal_historical_version_time": "UNKNOWN",
        })
    return rows


def _verified_fill(candidate, sent, limit):
    if candidate is None:
        return None, None
    quantity = int(candidate["field_3"])
    price = positive_usd(candidate["field_4"])
    if sent * quantity <= 0 or abs(quantity) > abs(sent) or price is None or not nominal_pass(sent, limit, price):
        raise ValueError("STOP сторона, количество или лимит исполнения")
    return quantity, price


def _present_limit(raw):
    limit = positive_usd(raw)
    if limit is None:
        raise ValueError("STOP нет сохраненного лимита")
    return limit


def _orders(saved, fills, active, marks):
    order_keys = set()
    checked = []
    for row in saved:
        year, model, signal, issue = _fill_key(row)
        sent = int(row["field_2"])
        limit = _present_limit(row["field_3"])
        phase = active.get((year, signal, issue))
        if phase is None:
            raise ValueError("STOP нет ключа выбранного состава или контрольной подачи")
        execution = phase["execution"]
        key = year, model, execution, issue
        if key in order_keys:
            raise ValueError("STOP неоднозначная связь подачи с исполнением")
        order_keys.add(key)
        attrs = check(sent, limit, phase, marks.get((issue, execution)))
        qty, fill_price = _verified_fill(fills.pop(key, None), sent, limit)
        price = attrs["r80_price"]
        checked.append(Order(
            year=year, model=model, signal=signal, execution=execution, issue=issue,
            active=phase["active"] == "1", cohort=cohort(phase), sent=sent, limit=limit,
            signal_r80=r80_price(phase, "signal"), signal_s04=s04_price(marks.get((issue, signal))),
            r80_price=price, s04_price=attrs["s04_price"], r80_ok=attrs["r80_ok"], s04_ok=attrs["s04_ok"],
            fill_qty=qty, fill_price=fill_price,
            boundary=threshold(sent, limit, price) if price is not None else None,
        ))
    if fills:
        raise ValueError("STOP исполнение без однозначной подачи")
    return sorted(checked, key=lambda val: (val.year, val.signal, val.issue, val.model))


def _verify_absent(rows, orders):
    projected = _unique(rows, lambda row: (int(row["year"]), row["model"], _date(row["execution"]), issue_id(row)), "absent")
    from_orders = {
        (order.year, order.model, order.execution, order.issue): order
        for order in orders if order.fill_qty is None
    }
    if projected.keys() != from_orders.keys():
        raise ValueError("STOP множество absent расходится со связками")
    for key, row in projected.items():
        order = from_orders[key]
        if (row["signal"], int(row["sent"]), _present_limit(row["limit"])) != (order.signal, order.sent, order.limit):
            raise ValueError("STOP поля absent расходятся с сохраненной подачей")


def build(folder, prior):
    active = _validated_active(_read(folder, "active"))
    marks = _unique(_read(folder, "marks"), _mark_key, "marks")
    fills = _unique(_read(prior, "r70_fills"), _fill_key, "fills")
    absent = _read(folder, "absent")
    with (folder / "scope.json").open(encoding="utf-8") as file:
        scope = json.load(file)["tables"]
    if (len(active), len(marks), len(absent)) != (scope["active.csv"], scope["marks.csv"], scope["absent.csv"]):
        raise ValueError("STOP контрольные счетчики проекции")
    orders = _orders(_read(prior, "r70_orders"), fills, active, marks)
    if {(order.year, order.signal, order.issue) for order in orders if not order.active} != {
        key for key, row in active.items() if row["active"] == "0"
    }:
        raise ValueError("STOP неполное покрытие контрольных подач")
    _verify_absent(absent, orders)
    return _coverage(active, marks), orders
