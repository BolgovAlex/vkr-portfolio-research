"""Фиксация двух правил на независимых снимках TEST до оглашения исходов."""

import csv
import json
from collections import defaultdict

from allocate import BUY_UNIT, MICRO_PER_CENT, _buy_cost, _rank, _required, _unconfirmed, allocate, baseline


MODELS = ("H", "B", "M")
BUDGETS = ("0", "1", "2", "ALL")
PACKAGE_FIELDS = ("model", "step", "nav", "opening", "reserve", "old80", "old10")
SIGNAL_FIELDS = ("model", "step", "key", "old", "mark", "sent", "limit", "active")
OUTPUT_FIELDS = ("model", "step", "budget", "status", "required", "keep", "released", "buys")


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


def sent_buys(problem):
    return {key: row["sent"] for key, row in sorted(problem["rows"].items()) if row["sent"] > 0}


def reserve(problem, buys):
    return sum(BUY_UNIT * problem["rows"][key]["limit"] * amount for key, amount in buys.items())


def source_controls(problem):
    holdings = [row["old"] * row["mark"] * MICRO_PER_CENT for row in problem["rows"].values()]
    nav = problem["nav"]
    return reserve(problem, sent_buys(problem)), 8 * nav - 10 * sum(holdings), nav - 10 * max(holdings)


def apply_buys(problem, overall, individual, buys):
    losses = 0
    position_effect = {}
    for key, quantity in buys.items():
        value, _, loss = _buy_cost(problem["rows"][key])
        losses += quantity * loss
        overall -= quantity * (8 * loss + 10 * value)
        position_effect[key] = quantity * 10 * value
    return overall, {
        key: slack - losses - position_effect.get(key, 0) for key, slack in individual.items()
    }


def apply_confirmations(overall, individual, sales, required):
    s80 = overall + sum(sales[key].overall_gain for key in required)
    confirmed = set(required)
    s10, issue = min(
        (slack + (sales[key].own_gain if key in confirmed else 0), key)
        for key, slack in individual.items()
    )
    return s80, s10, issue


def margins(problem, buys, required):
    overall, individual, sales = _unconfirmed(problem)
    after80, after10 = apply_buys(problem, overall, individual, buys)
    return apply_confirmations(after80, after10, sales, required)


def check_result(problem, budget, result, fixed=None):
    """Проверить свидетельство и первую лишнюю акцию каждой сокращенной строки."""
    overall, individual, sales = _unconfirmed(problem)
    rank = _rank(sales, "overall_gain")

    def admissible(buys):
        s80, s10 = apply_buys(problem, overall, individual, buys)
        if fixed is not None:
            return fixed if min(apply_confirmations(s80, s10, sales, fixed)[:2]) >= 0 else None
        return _required(s80, s10, sales, rank, budget)

    if result["status"] == "STOP":
        if admissible({}) is not None:
            raise ValueError("STOP: нулевые покупки оказались допустимыми")
        return 0
    kept = result["buys"]
    witness = admissible(kept)
    if witness is None or witness != result["required"]:
        raise ValueError("STOP: набор подтверждений не совпал с точной проверкой")
    asked = sent_buys(problem)
    if reserve(problem, asked) - reserve(problem, kept) != result["released"]:
        raise ValueError("STOP: не сошелся высвобожденный резерв")
    previous, tested = {}, 0
    for key, quantity in asked.items():
        accepted = kept.get(key, 0)
        if accepted < quantity:
            if admissible(previous | {key: accepted + 1}) is not None:
                raise ValueError(f"STOP: на строке {key} возможна еще одна акция")
            tested += 1
        if accepted:
            previous[key] = accepted
    return tested


def study(packets, controls):
    joint, fixed = {}, {}
    checked = dict(allocation=0, baseline=0)
    for model, step in sorted(packets, key=lambda key: (MODELS.index(key[0]), key[1])):
        current = (model, step)
        problem = packets[current]
        sale_order = sorted(
            (key for key, row in problem["rows"].items() if row["sent"] < 0),
            key=lambda key: (problem["rows"][key]["sent"] * problem["rows"][key]["mark"], key),
        )
        for budget in BUDGETS:
            k = len(sale_order) if budget == "ALL" else int(budget)
            key = (model, step, budget)
            joint[key] = allocate(problem, k)
            fixed[key] = baseline(problem, k)
            checked["allocation"] += check_result(problem, min(k, len(sale_order)), joint[key])
            checked["baseline"] += check_result(problem, min(k, len(sale_order)), fixed[key],
                                                tuple(sorted(sale_order[:k])))
        if source_controls(problem) != controls[current]:
            raise ValueError(f"STOP: не совпали контрольные поля пакета {current}")
    return joint, fixed, checked


def outcome_rows(solutions):
    for (model, step, budget), answer in solutions.items():
        yield dict(
            model=model, step=step, budget=budget, status=answer["status"],
            required=json.dumps(answer["required"], separators=(",", ":"), ensure_ascii=False)
            if answer["required"] is not None else None,
            keep=answer["keep"], released=answer["released"],
            buys=json.dumps(answer["buys"], sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            if answer["buys"] is not None else None,
        )
