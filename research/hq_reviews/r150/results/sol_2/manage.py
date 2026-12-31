"""Локальный расчет учебных заявок из одного JSON"""

import argparse
from decimal import Decimal
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import CHECKS, FEE, PERMITTED, ZERO, audits, plan, trim_buys


ARM = "J"


class InputError(ValueError):
    pass


def _number(value):
    if not isinstance(value, (int, str, Decimal)) or type(value) is bool:
        raise InputError("Денежные величины и доли должны быть числами или строками")
    try:
        return Q(value)
    except (ValueError, ArithmeticError):
        raise InputError("Некорректное число") from None


def _read(document):
    capital = _number(document["capital_usd"])
    exits = _number(document["exit_usd"])
    due = _number(document["due_fraction"])
    remaining = _number(document["remaining_fraction"])
    confirmed = document.get("exit_confirmed")
    if capital <= 0 or min(exits, due, remaining) < 0:
        raise InputError("Капитал должен быть положительным, выходы и требования неотрицательными")
    if confirmed is not None and type(confirmed) is not bool:
        raise InputError("Подтверждение выхода должно быть true или false")
    positions = document["positions"]
    if not isinstance(positions, list):
        raise InputError("Позиции должны быть списком")

    labels, marks, held, goals, target = [], [], [], [], []
    for item in positions:
        label, shares = item["label"], item["shares"]
        if not isinstance(label, str) or not label.strip() or label in labels:
            raise InputError("Метки позиции должны быть непустыми и уникальными")
        if type(shares) is not int or shares < 0:
            raise InputError("Остатки должны быть целыми неотрицательными количествами")
        price = item["price_usd"]
        price = _number(price) if price is not None else None
        goal = _number(item["target_fraction"])
        if goal < 0 or (price is not None and price <= 0):
            raise InputError("Цена должна быть положительной, цель неотрицательной")
        z = price / capital if price is not None else None
        labels.append(label)
        marks.append(z)
        held.append(shares)
        goals.append(goal)
        target.append(goal // z if z is not None else 0)

    unknown = any(m and z is None for m, z in zip(held, marks, strict=True))
    partial = any(q and z is None for q, z in zip(goals, marks, strict=True))
    status = "UNKNOWN" if unknown else ("PARTIAL" if partial else "FULL")
    row = dict(V=capital, e=exits / capital, z=tuple(marks), m=tuple(held), due=due,
               remaining=remaining, exit_confirmed=confirmed is True,
               plans={ARM: dict(status=status, n=tuple(target))})
    return row, labels


def _render(value):
    """Точное десятичное значение либо обыкновенная дробь"""
    denominator = value.denominator
    exponents = []
    for prime in (2, 5):
        exponent = 0
        while denominator % prime == 0:
            denominator //= prime
            exponent += 1
        exponents.append(exponent)
    places = max(exponents)
    if denominator != 1 or not places:
        return str(value)
    scale = 10 ** places
    whole, fraction = divmod(abs(value.numerator) * scale // value.denominator, scale)
    sign = "-" if value < 0 else ""
    return f"{sign}{whole}.{fraction:0{places}d}"


def _amounts(row, n):
    full, worst = audits(row, n)

    def usd(value):
        return _render(row["V"] * value)

    return dict(
        capital_before_usd=usd(Q(1)), available_before_usd=usd(full.cash_before),
        buy_reserve_usd=usd(full.reserve),
        pending_receipts_usd=dict(
            confirmed_exits=usd((1 - FEE) * full.exit),
            current_sales_full=usd((1 - FEE) * full.sales),
            current_sales_minimum=usd((1 - FEE) * worst.sales),
            spendable_on_current_buys=usd(ZERO),
        ),
        full=dict(capital_after_fee_usd=usd(full.capital), cash_at_next_mark_usd=usd(full.cash_after),
                  fee_usd=usd(full.fee), margins_usd={key: usd(full.margins[key]) for key in CHECKS}),
        worst=dict(capital_after_fee_usd=usd(worst.capital), cash_at_next_mark_usd=usd(worst.cash_after),
                   fee_usd=usd(worst.fee), margins_usd={key: usd(worst.margins[key]) for key in CHECKS}),
    )


def evaluate_document(document, repair=False):
    row, labels = _read(document)
    n = row["plans"][ARM]["n"]
    initial = plan(row, ARM)
    decision, adjustment = initial, None
    if repair and initial["status"] == "BLOCK" and set(initial["reasons"]) <= set(CHECKS):
        adjusted = trim_buys(row, ARM, n)
        if adjusted["status"] == "TRIM":
            n = adjusted["n"]
            decision = plan(row, ARM, n)
            if decision["status"] not in PERMITTED:
                raise ValueError("Сверка исправленного пакета")
            adjustment = dict(status="TRIM", original_reasons=initial["reasons"],
                              used_scale=_render(adjusted["t"]), first_rejected_scale=_render(adjusted["upper"]),
                              upper_closed=adjusted["upper_closed"])
        else:
            adjustment = adjusted

    measurable = decision["status"] in PERMITTED or (
        decision["status"] == "BLOCK" and set(decision["reasons"]) <= set(CHECKS)
    )
    result = dict(mode="TEACHING", **decision, adjustment=adjustment, positions=None, accounting=None)
    if measurable:
        allowed = decision["status"] in PERMITTED
        result["positions"] = [
            dict(label=label, held=have, target_for_check=want,
                 retained_if_submitted=min(have, want) if allowed else None)
            for label, have, want in zip(labels, row["m"], n, strict=True)
        ]
        result["accounting"] = _amounts(row, n)
    return result


def read_document(path):
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Проверка целых заявок учебного портфеля")
    parser.add_argument("portfolio", type=Path, help="вымышленный входной JSON")
    parser.add_argument("--repair-buys", action="store_true", help="сократить только покупки при отказе")
    args = parser.parse_args(argv)
    try:
        result = evaluate_document(read_document(args.portfolio), args.repair_buys)
    except OSError:
        result = dict(mode="TEACHING", status="UNKNOWN", signed=None, reasons=["INPUT_FILE"])
    except InputError as error:
        result = dict(mode="TEACHING", status="BLOCK", signed=None, reasons=["INPUT"], diagnostic=str(error))
    except (KeyError, TypeError, ValueError, ArithmeticError):
        result = dict(mode="TEACHING", status="BLOCK", signed=None, reasons=["INPUT_OR_BALANCE"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"ALLOW": 0, "HOLD": 0, "UNKNOWN": 3}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
