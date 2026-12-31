"""Локальная проверка целых учебных действий при неизвестных ценах"""

import argparse
from decimal import Decimal
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import _check, feed


ZERO = Q(0)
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


def _amount(value):
    if value is None:
        return None
    result = _number(value)
    if result < 0:
        raise InputError("Денежные величины и доли должны быть неотрицательными")
    return result


def _flag(document, key):
    value = document.get(key)
    if value is not None and type(value) is not bool:
        raise InputError("Подтверждения должны быть true или false")
    return value is True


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


def _read(document):
    capital = _number(document["capital_usd"])
    exits = _amount(document.get("exit_usd"))
    due = _amount(document["due_fraction"])
    past = _amount(document["past_fraction"])
    radius = _number(document.get("radius", "1/10"))
    if capital <= 0 or due is None or past is None or not 0 <= radius <= 1:
        raise InputError("Проверьте капитал, старые обязательства и радиус от нуля до единицы")
    positions = document["positions"]
    if not isinstance(positions, list):
        raise InputError("Позиции должны быть списком")

    labels, marks, held, target, frozen, known, locked = set(), [], [], [], [], [], []
    missing_buy = False
    for i, item in enumerate(positions):
        label, shares = item["label"], item.get("shares")
        if not isinstance(label, str) or not label.strip() or label in labels:
            raise InputError("Метки позиции должны быть непустыми и уникальными")
        if shares is not None and (type(shares) is not int or shares < 0):
            raise InputError("Известный остаток должен быть целым неотрицательным количеством")
        labels.add(label)
        price = _amount(item.get("price_usd"))
        if price == 0:
            raise InputError("Известная цена должна быть положительной")
        goal = _amount(item.get("target_fraction"))
        if price is None:
            missing_buy |= bool(goal)
            value = _amount(item.get("frozen_value_usd"))
            if shares == 0:
                if value not in (None, ZERO):
                    raise InputError("Нулевой остаток противоречит ненулевой оценке")
                value = ZERO
            status = "CONFIRMED_ZERO" if shares == 0 else ("NO_AMOUNT" if value is None else "FROZEN")
            interval = None if value is None else [_render(value * (1 - radius)), _render(value * (1 + radius))]
            locked.append(dict(label=label, shares=shares, status=status,
                               base_value_usd=None if value is None else _render(value),
                               value_range_usd=interval, signed=None))
            marks.append(None)
            held.append(0)
            target.append(0)
            frozen.append(None if value is None else value / capital)
        else:
            if shares is None:
                raise InputError("Для известной цены нужен подтвержденный целый остаток")
            if goal is None:
                raise InputError("Для известной цены нужна целевая доля")
            z = price / capital
            marks.append(z)
            held.append(shares)
            target.append(goal // z)
            frozen.append(ZERO)
            known.append((i, label, shares, target[-1]))

    total = None if None in frozen else sum(frozen, ZERO)
    exit_fraction = None if exits is None else exits / capital
    free = None if total is None or exits is None else 1 - exit_fraction - total - sum(
        (q * z for q, z in zip(held, marks, strict=True) if z is not None), ZERO)
    source = "UNKNOWN" if total is None or total > 0 else ("PARTIAL" if missing_buy else "FULL")
    row = dict(V=capital, z=tuple(marks), m=tuple(held), C=total, frozen=tuple(frozen), free0=free,
               e=exit_fraction, due=due, past=past, plans={ARM: dict(status=source, n=tuple(target))},
               exit_confirmed=_flag(document, "exit_confirmed"),
               proceeds_by_next_mark_confirmed=_flag(document, "proceeds_by_next_mark_confirmed"),
               liquidation_assumed=_flag(document, "liquidation_assumed"))
    return row, radius, known, locked


def _accounting(row, radius, margins):
    def usd(value):
        return _render(row["V"] * value)

    width = None if row["C"] is None else radius * row["C"]
    result = dict(
        reference_capital_usd=usd(Q(1)),
        capital_range_before_costs_usd=None if width is None else [usd(1 - width), usd(1 + width)],
        cash_before_buys_usd=None if row["free0"] is None else usd(row["free0"]),
        buy_reserve_usd=None,
        expected_receipts_usd=None,
        margins_usd=None,
    )
    if margins is None:
        return result
    signed = feed.signed(row, row["plans"][ARM]["n"])
    sales = sum((-q * z for q, z in zip(signed, row["z"], strict=True) if q is not None and q < 0), ZERO)
    missed = sum((z for q, z in zip(signed, row["z"], strict=True) if q is not None and q < 0), ZERO)
    result.update(
        buy_reserve_usd=usd(row["free0"] - margins["free"]),
        expected_receipts_usd=dict(
            confirmed_exits=usd((1 - feed.F) * row["e"]),
            current_sales_full=usd((1 - feed.F) * sales),
            current_sales_minimum=usd((1 - feed.F) * (sales - missed)),
            spendable_on_current_buys=usd(ZERO),
        ),
        margins_usd={key: usd(margins[key]) for key in feed.CHECKS},
    )
    return result


def evaluate_document(document):
    row, radius, known, frozen = _read(document)
    decision, reasons, margins = _check(row, ARM, radius)
    signed = decision["signed"]
    priced = [dict(label=label, held=have, target_for_check=want,
                   signed=None if signed is None else signed[i]) for i, label, have, want in known]
    return dict(mode="TEACHING", **decision, reasons=reasons, radius=_render(radius),
                source_status=row["plans"][ARM]["status"],
                known_positions=priced, frozen_positions=frozen, accounting=_accounting(row, radius, margins))


def read_document(path):
    return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Учебный допуск по известной части портфеля")
    parser.add_argument("portfolio", type=Path, help="вымышленный входной JSON")
    args = parser.parse_args(argv)
    try:
        result = evaluate_document(read_document(args.portfolio))
    except OSError:
        result = dict(mode="TEACHING", status="UNKNOWN", signed=None, reasons=["INPUT_FILE"])
    except InputError as error:
        result = dict(mode="TEACHING", status="BLOCK", signed=None, reasons=["INPUT"], diagnostic=str(error))
    except (KeyError, TypeError, ValueError, ArithmeticError):
        result = dict(mode="TEACHING", status="BLOCK", signed=None, reasons=["INPUT_OR_BALANCE"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return {"CONDITIONAL": 0, "HOLD": 0, "UNKNOWN": 3}.get(result["status"], 2)


if __name__ == "__main__":
    raise SystemExit(main())
