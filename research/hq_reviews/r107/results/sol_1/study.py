"""Пригодность очереди по одному пакету до оглашения исполнений."""

import csv
from collections import defaultdict

from allocate import BUY_UNIT, MICRO_PER_CENT, _base, _buy_cost, allocate


MODELS = ("H", "B", "M")
MODES = ("I", "II")
PACKAGE_FIELDS = ("model", "step", "nav", "opening", "reserve", "old80", "old10")
SIGNAL_FIELDS = ("model", "step", "key", "old", "mark", "sent", "limit", "active")
ALLOCATION_FIELDS = ("model", "step", "mode", "status", "keep", "released")
BUY_FIELDS = ("model", "step", "mode", "key", "sent", "keep", "reserve_micro")


def csv_rows(path, fields):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"STOP: не совпал заголовок {path.name}")
        yield from reader


def int_field(row, key):
    value = row[key]
    if value in ("", None):
        raise ValueError(f"UNKNOWN: в строке отсутствует {key}")
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"STOP: поле {key} не содержит целое число") from error


def read_packets(package_path, signal_path):
    packets = {}
    controls = {}
    active = defaultdict(dict)
    for row in csv_rows(package_path, PACKAGE_FIELDS):
        key = (row["model"], int_field(row, "step"))
        if key in packets:
            raise ValueError(f"STOP: повтор пакета {key}")
        packets[key] = dict(nav=int_field(row, "nav"), opening=int_field(row, "opening"), rows={})
        controls[key] = tuple(int_field(row, k) for k in ("reserve", "old80", "old10"))
    for row in csv_rows(signal_path, SIGNAL_FIELDS):
        key = (row["model"], int_field(row, "step"))
        issue = row["key"]
        if key not in packets or issue in packets[key]["rows"]:
            raise ValueError(f"STOP: нет единственного пакета для строки {key}, {issue}")
        packets[key]["rows"][issue] = dict(
            old=int_field(row, "old"), mark=int_field(row, "mark"), sent=int_field(row, "sent"),
            limit=None if row["limit"] == "" else int_field(row, "limit"),
        )
        flag = int_field(row, "active")
        if flag not in (0, 1):
            raise ValueError(f"STOP: поле active пакета {key}, {issue}")
        active[key][issue] = flag
    return packets, controls, active


def controls_for(problem):
    holdings = [row["old"] * row["mark"] * MICRO_PER_CENT for row in problem["rows"].values()]
    reserve_total = reserve(problem, sent_buys(problem))
    nav = problem["nav"]
    return reserve_total, 8 * nav - 10 * sum(holdings), nav - 10 * max(holdings)


def sent_buys(problem):
    return {key: row["sent"] for key, row in sorted(problem["rows"].items()) if row["sent"] > 0}


def reserve(problem, buys):
    return sum(BUY_UNIT * problem["rows"][key]["limit"] * amount for key, amount in buys.items())


def margins(problem, mode, buys):
    s80, individual = _base(problem, mode)
    losses = 0
    for key, quantity in buys.items():
        value, _, loss = _buy_cost(problem["rows"][key])
        losses += loss * quantity
        s80 -= (8 * loss + 10 * value) * quantity
        individual[key] -= 10 * value * quantity
    least, issue = min((value, key) for key, value in individual.items())
    return s80, least - losses, issue


def verify_maximal(problem, mode, result):
    """Проверка принятого вектора и первой большей заявки на каждой сокращенной строке."""
    s80, s10, _ = margins(problem, mode, result["buys"] or {})
    if result["status"] == "STOP":
        if min(s80, s10) >= 0:
            raise ValueError("STOP: нулевые покупки оказались допустимыми")
        return 0
    if min(s80, s10) < 0:
        raise ValueError("STOP: принят вектор с отрицательным запасом")
    asked, kept = sent_buys(problem), result["buys"]
    if result["released"] != reserve(problem, asked) - reserve(problem, kept):
        raise ValueError("STOP: не сошелся высвобожденный резерв")
    previous = {}
    tested = 0
    for key, quantity in asked.items():
        accepted = kept.get(key, 0)
        if accepted < quantity:
            larger = previous | {key: accepted + 1}
            s80, s10, _ = margins(problem, mode, larger)
            if min(s80, s10) >= 0:
                raise ValueError(f"STOP: на строке {key} возможна еще одна акция")
            tested += 1
        if accepted:
            previous[key] = accepted
    return tested


def study(packets, controls):
    allocations, positions, checked = {}, [], 0
    for key in sorted(packets, key=lambda k: (MODELS.index(k[0]), k[1])):
        problem = packets[key]
        for mode in MODES:
            answer = allocate(problem, mode)
            checked += verify_maximal(problem, mode, answer)
            model, step = key
            allocations[(model, step, mode)] = answer
            for issue, quantity in (answer["buys"] or {}).items():
                row = problem["rows"][issue]
                positions.append(dict(
                    model=model, step=step, mode=mode, key=issue, sent=row["sent"],
                    keep=quantity, reserve_micro=BUY_UNIT * row["limit"] * quantity,
                ))
        if controls_for(problem) != controls[key]:
            raise ValueError(f"STOP: не совпали контрольные поля пакета {key}")
    return allocations, positions, checked


def allocation_rows(allocations):
    for (model, step, mode), result in allocations.items():
        yield dict(model=model, step=step, mode=mode, **{
            field: result[field] for field in ("status", "keep", "released")
        })


def order_counterexample():
    rows = {f"T{i:03}": dict(old=1, mark=750, sent=0, limit=None) for i in range(10)}
    rows |= {"A": dict(old=0, mark=400, sent=1, limit=400), "B": dict(old=0, mark=100, sent=5, limit=100)}
    problem = dict(nav=100_000_000, opening=25_000_000, rows=rows)
    result = allocate(problem, "I")
    vectors = (("FIXED", result["buys"]), ("REVERSED", {"B": 4}), ("ONE_MORE_B", {"B": 5}))
    alternatives = []
    for label, buys in vectors:
        s80, s10, issue = margins(problem, "I", buys)
        alternatives.append(dict(
            case=label, buys=buys, keep=sum(buys.values()), s80=s80, s10=s10, issue=issue,
            reserve_micro=reserve(problem, buys),
        ))
    return alternatives
