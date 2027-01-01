"""Локальный расчет двух целых заявок на учебном счете"""

import argparse
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import feed, reconstruct


EXAMPLE = {
    "currency": "USD",
    "cash": "240.00",
    "exit_gross": "800.00",
    "positions": [
        {"id": "TEST_S", "quantity": 20, "price": "55.25", "weight": "0"},
        {"id": "TEST_A", "quantity": 0, "price": "14.00", "weight": "0.10"},
        {"id": "TEST_B", "quantity": 1, "price": "27.00", "weight": "0.09"},
        {"id": "TEST_C", "quantity": 0, "price": "16.00", "weight": "0.09"},
    ],
}


@dataclass(frozen=True, slots=True)
class Position:
    key: str
    quantity: int
    price: Fraction | None
    weight: Fraction


def _decimal(value, field):
    feed.require(isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value),
                 f"{field} должен быть неотрицательной десятичной строкой")
    return Fraction(value)


def _text(value):
    """Точное десятичное представление входных цен, выплат и комиссии"""
    denominator = value.denominator
    powers = []
    for factor in (2, 5):
        count = 0
        while denominator % factor == 0:
            denominator //= factor
            count += 1
        powers.append(count)
    if denominator != 1:
        return str(value)
    places = max(powers)
    digits = str(abs(value.numerator) * 10**places // value.denominator).zfill(places + 1)
    sign = "-" if value < 0 else ""
    return sign + (digits[:-places] + "." + digits[-places:] if places else digits)


def _positions(raw):
    feed.require(isinstance(raw, list), "positions должен быть списком")
    positions = []
    for item in raw:
        key, quantity = item["id"], item["quantity"]
        feed.require(isinstance(key, str) and bool(key.strip()) and key.isprintable(),
                     "Некорректное имя позиции")
        feed.require(type(quantity) is int and quantity >= 0, "Количество должно быть целым")
        price = None if item["price"] is None else _decimal(item["price"], "price")
        feed.require(price is None or price > 0, "Цена акции должна быть положительной")
        positions.append(Position(key, quantity, price, _decimal(item["weight"], "weight")))
    feed.require(len({p.key for p in positions}) == len(positions), "Повтор позиции")
    feed.require(all(p.weight <= feed.ISSUE for p in positions)
                 and sum((p.weight for p in positions), feed.ZERO) <= feed.STOCK,
                 "Вес не выше 0.1 на бумагу, сумма не выше 0.8")
    return positions


def _holding(p, sell=0, first=0, second=0):
    interim = p.quantity - sell + first
    return {
        "id": p.key,
        "mark_usd": None if p.price is None else _text(p.price),
        "weight": _text(p.weight),
        "quantity": p.quantity,
        "sell": sell,
        "buy_first": first,
        "after_first": interim,
        "buy_second": second,
        "limit_second_usd": _text(p.price * (1 + feed.S)) if second else None,
        "final": interim + second,
    }


def quote(document):
    """План и условные состояния счета без приема торговых поручений"""
    feed.require(document["currency"] == "USD", "Денежная единица USD")
    cash = _decimal(document["cash"], "cash")
    exit_gross = _decimal(document["exit_gross"], "exit_gross")
    positions = _positions(document["positions"])
    unknown_old = [p.key for p in positions if p.price is None and p.quantity]
    if unknown_old:
        return {"status": "STOP", "reason": "Нет цены удерживаемой позиции",
                "unknown_positions": unknown_old}

    known = [p for p in positions if p.price is not None and (p.quantity or p.weight)]
    nav = cash + exit_gross + feed.amount((p.price for p in known), (p.quantity for p in known))
    feed.require(nav > 0, "Входящий капитал должен быть положительным")
    row = feed.account(
        (p.quantity for p in known), (p.price / nav for p in known),
        (p.weight for p in known), exit_gross / nav,
    )
    feed.require(row["cash"] * nav == cash, "Сверка входящей кассы")
    plan = feed.plans(row)["STEP"]
    flow = reconstruct(row, plan)
    by_key = {
        p.key: _holding(p, sale, first, second)
        for p, sale, first, second in zip(known, plan["sell"], plan["first"], plan["second"],
                                          strict=True)
    }
    pending = flow.second_at_mark > 0
    omitted = [p.key for p in positions if p.price is None and p.weight > 0]
    status = "PARTIAL" if omitted else "FULL" if any(p.weight for p in positions) else "EXIT"

    money = {
        "nav_before": nav,
        "cash_before": cash,
        "confirmed_exit_gross": exit_gross,
        "gross_sales": plan["sold"] * nav,
        "sales_fee": plan["sold"] * feed.F * nav,
        "first_debit": flow.first * nav,
        "first_fee": plan["P1"] * feed.F * nav,
        "cash_before_credit": flow.cash_before_credit * nav,
        "receivable": flow.net_sales * nav,
        "cash_after_full_credit": flow.cash_after_credit * nav,
        "second_debit_at_limit": flow.second_at_limit * nav,
        "second_fee_at_limit": plan["P2"] * (1 + feed.S) * feed.F * nav,
        "cash_after_second_at_limit": flow.cash_after_second * nav,
    }
    return {
        "scope": "TEST",
        "status": status,
        "second_markup_limit_bp": int(feed.S * 10000) if pending else None,
        "second_before_full_credit": "STOP" if pending else "NO_ORDER",
        "second_after_full_credit_at_limit": "READY" if pending else "NO_ORDER",
        "omitted_new": omitted,
        "positions": [by_key.get(p.key) or _holding(p) for p in positions],
        "money_usd": {k: _text(v) for k, v in money.items()},
    }


def display(report):
    if report["status"] == "STOP":
        skipped = ", ".join(report.get("unknown_positions", []))
        return f"STOP - {report['reason']}" + (f"\nПозиции UNKNOWN - {skipped}" if skipped else "")
    m = report["money_usd"]
    columns = [("Акция", "Цена", "Вес", "Было", "Продать", "Купить 1",
                "После 1", "Купить 2", "Цена ≤", "Итог")]
    lines = [
        f"Учебный счет - {report['status']}, валюта USD",
        f"Входящий капитал {m['nav_before']}, свободная касса {m['cash_before']}",
        f"Выходы вне списка до комиссии {m['confirmed_exit_gross']}",
        "Зачисление и исполнение приведены как условия примера",
        "",
    ]
    for p in report["positions"]:
        fields = (
            p["id"], p["mark_usd"] or "UNKNOWN", p["weight"], p["quantity"], p["sell"],
            p["buy_first"], p["after_first"], p["buy_second"], p["limit_second_usd"] or "-",
            p["final"],
        )
        columns.append(tuple(map(str, fields)))
    widths = tuple(max(map(len, col)) for col in zip(*columns, strict=True))
    lines.extend("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
                 .rstrip() for row in columns)
    if report["omitted_new"]:
        lines.append("Новые покупки без отметок - " + ", ".join(report["omitted_new"]))
    lines.extend([
        "",
        f"Продажи {m['gross_sales']}, комиссия {m['sales_fee']}, к получению {m['receivable']}",
        f"Покупка 1 - списание {m['first_debit']}, включая комиссию {m['first_fee']}",
        f"До зачисления доступно {m['cash_before_credit']}, покупка 2 - "
        f"{report['second_before_full_credit']}",
        f"При полном зачислении доступно {m['cash_after_full_credit']}, покупка 2 - "
        f"{report['second_after_full_credit_at_limit']} при цене в лимите",
        f"Покупка 2 на пределе - списание {m['second_debit_at_limit']}, "
        f"включая комиссию {m['second_fee_at_limit']}",
        f"Условный остаток после второй покупки {m['cash_after_second_at_limit']}",
    ])
    if report["second_markup_limit_bp"] is not None:
        lines.append(f"Надбавка к исходной цене не выше {report['second_markup_limit_bp']} б.п.")
    return "\n".join(lines)


def _unique(items):
    result = dict(items)
    feed.require(len(result) == len(items), "Повтор поля JSON")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", nargs="?", type=Path, help="Учебный JSON, по умолчанию пример")
    parser.add_argument("--json", action="store_true", help="Вывести машиночитаемый отчет")
    args = parser.parse_args()
    try:
        document = (EXAMPLE if args.account is None else
                    json.loads(args.account.read_text(encoding="utf-8"), object_pairs_hook=_unique))
        report = quote(document)
    except OSError:
        report = {"status": "STOP", "reason": "Не удалось прочитать учебный JSON"}
    except (ValueError, KeyError, TypeError) as err:
        report = {"status": "STOP", "reason": str(err)}
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else display(report))
    return 2 if report["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main())
