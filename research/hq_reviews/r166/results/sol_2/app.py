"""Локальная проверка целых заявок на счете с замороженными бумагами"""

import argparse
from dataclasses import dataclass
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import feed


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
    "frozen": [
        {"id": "TEST_LOCK", "upper_usd": "90.00", "weight": "0.08",
         "basis": "Верхняя граница задана условием учебного примера"},
    ],
}
FAILURES = {
    "money": "касса",
    "known": "цель известных бумаг",
    "stocks": "лимит 80% на акции",
    "frozen": "граница доли замороженной бумаги",
}


@dataclass(frozen=True, slots=True)
class Position:
    key: str
    quantity: int
    price: Fraction | None
    weight: Fraction


@dataclass(frozen=True, slots=True)
class Frozen:
    key: str
    upper: Fraction
    weight: Fraction
    basis: str


def _decimal(value, field):
    feed.require(isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value),
                 f"{field} должен быть неотрицательной десятичной строкой")
    return Fraction(value)


def _text(value):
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


def _name(item):
    key = item["id"]
    feed.require(isinstance(key, str) and bool(key.strip()) and key.isprintable(),
                 "Некорректное имя позиции")
    return key


def _known(raw):
    feed.require(isinstance(raw, list), "positions должен быть списком")
    positions = []
    for item in raw:
        qty = item["quantity"]
        feed.require(type(qty) is int and qty >= 0, "Количество должно быть целым")
        mark = item["price"]
        feed.require(mark is not None or not qty, "Старая бумага без цены требует верхней границы")
        price = None if mark is None else _decimal(mark, "price")
        feed.require(price is None or price > 0, "Цена известных акций должна быть положительной")
        positions.append(Position(_name(item), qty, price, _decimal(item["weight"], "weight")))
    return positions


def _frozen(raw):
    feed.require(isinstance(raw, list) and raw, "Нужны замороженные позиции с верхней границей")
    positions = []
    for item in raw:
        feed.require("price" not in item and "quantity" not in item,
                     "Для замороженной бумаги задаются граница и вес")
        upper = _decimal(item.get("upper_usd"), "upper_usd замороженной бумаги")
        basis = item.get("basis")
        feed.require(upper > 0 and isinstance(basis, str) and bool(basis.strip())
                     and basis.isprintable(), "Нужна положительная верхняя граница с обоснованием")
        positions.append(Frozen(_name(item), upper, _decimal(item["weight"], "weight"), basis))
    return positions


def _input(document):
    feed.require(isinstance(document, dict) and document.get("currency") == "USD",
                 "Требуется учебный счет в USD")
    cash = _decimal(document["cash"], "cash")
    exit_gross = _decimal(document["exit_gross"], "exit_gross")
    frozen = _frozen(document.get("frozen"))
    supplied = _known(document["positions"])
    all_positions = (*supplied, *frozen)
    feed.require(len({p.key for p in all_positions}) == len(all_positions), "Повтор позиции")
    feed.require(all(p.weight <= feed.ISSUE for p in all_positions)
                 and sum((p.weight for p in all_positions), feed.ZERO) <= feed.STOCK, "Доли")
    positions = [p for p in supplied if p.price is not None]
    omitted = [p.key for p in supplied if p.price is None and p.weight > 0]
    nav = cash + exit_gross + feed.amount(
        (p.price for p in positions), (p.quantity for p in positions)
    ) + sum((p.upper for p in frozen), feed.ZERO)
    feed.require(nav > 0, "База счета должна быть положительной")
    row = feed.account(
        (p.quantity for p in positions), (p.price / nav for p in positions),
        (p.weight for p in positions), exit_gross / nav,
        ((p.upper / nav, p.weight) for p in frozen),
    )
    feed.require(row["cash"] * nav == cash, "Сверка гарантированной входящей кассы")
    return nav, row, positions, frozen, omitted


def _cash(row, packet, nav):
    net = packet["sold"] * (1 - feed.F)
    first = packet["P1"] * (1 + feed.F)
    second = packet["P2"] * (1 + feed.F) * (1 + feed.S)
    available = packet["before"] + net
    feed.require(packet["before"] == row["cash"] - first
                 and packet["after"] == available - second,
                 "Сверка двух списаний")
    ranges = {
        "before_orders": row["cash"],
        "before_credit": packet["before"],
        "after_full_credit": available,
        "after_second_at_limit": packet["after"],
    }
    return {
        "first_debit": _text(first * nav),
        "receivable": _text(net * nav),
        "second_debit_at_limit": _text(second * nav),
        **{key: {"min": _text(v * nav), "max": _text((v + row["U"]) * nav)}
           for key, v in ranges.items()},
    }


def _orders(positions, packet):
    return [
        {
            "id": pos.key,
            "mark_usd": _text(pos.price),
            "weight": _text(pos.weight),
            "quantity": pos.quantity,
            "sell": sell,
            "buy_first": first,
            "after_first": pos.quantity - sell + first,
            "buy_second": second,
            "limit_second_usd": _text(pos.price * (1 + feed.S)) if second else None,
            "final": end,
        }
        for pos, sell, first, second, end in zip(
            positions, packet["sell"], packet["first"], packet["second"], packet["q"], strict=True
        )
    ]


def quote(document, mode="TARGET", bp=feed.PRIMARY):
    """Выбранный допуск определяет, можно ли показать исполнимый пакет"""
    feed.require(mode in feed.MODES and type(bp) is int and bp in feed.BPS, "Режим или переоценка")
    nav, row, positions, frozen, omitted = _input(document)
    packet = feed.package(row, feed.PRIMARY)
    violations = {k: sorted(feed.failures(row, packet, k, bp)) for k in feed.MODES}
    passed = not violations[mode]
    result = {
        "scope": "TEST",
        "status": "PASS" if passed else "STOP",
        "mode": mode,
        "plan_bp": feed.PRIMARY,
        "stress_bp": bp,
        "base_usd": _text(nav),
        "confirmed_exit_gross_usd": _text(row["e"] * nav),
        "failures": violations,
        "target_departure": bool(passed and violations["TARGET"]),
        "omitted_new": omitted,
        "frozen": [
            {"id": p.key, "upper_usd": _text(p.upper),
             "weight": _text(p.weight), "basis": p.basis}
            for p in frozen
        ],
    }
    if passed:
        pending = packet["P2"] > 0
        result.update(
            action=packet["action"],
            orders=_orders(positions, packet),
            cash_usd=_cash(row, packet, nav),
            second_before_full_credit="STOP" if pending else "NO_ORDER",
            second_after_full_credit_at_limit="READY" if pending else "NO_ORDER",
            second_markup_limit_bp=int(feed.S * 10000) if pending else None,
        )
    return result


def display(report):
    if "failures" not in report:
        return "STOP - " + report["reason"]
    lines = [
        f"Учебный счет - {report['status']}, выбран {report['mode']}",
        f"База {report['base_usd']} USD, пакет под ±{report['plan_bp']} б.п., "
        f"проверка при ±{report['stress_bp']} б.п.",
        f"Выходы вне состава до комиссии {report['confirmed_exit_gross_usd']} USD",
    ]
    for mode, failed in report["failures"].items():
        outcome = "STOP - " + ", ".join(FAILURES[k] for k in failed) if failed else "PASS"
        lines.append(f"{mode} - {outcome}")
    if report["mode"] == "LIMIT":
        lines.append(
            "ОТСТУПЛЕНИЕ ОТ ЦЕЛИ - пакет проходит только с LIMIT"
            if report["target_departure"] else
            "LIMIT - замороженные бумаги проверяются по обязательному лимиту 10%"
        )
    if report["omitted_new"]:
        lines.append("Новые покупки без отметок пропущены - " + ", ".join(report["omitted_new"]))
    lines.append("Замороженные позиции - верхние границы, USD")
    for p in report["frozen"]:
        lines.append(f"{p['id']}  ≤ {p['upper_usd']}  цель {p['weight']}  {p['basis']}")
    if report["status"] == "STOP":
        lines.append("В выбранном режиме заявки остановлены")
        return "\n".join(lines)

    columns = [("Бумага", "Цена", "Вес", "Было", "Продать", "Купить 1",
                "После 1", "Купить 2", "Цена ≤", "Итог")]
    for p in report["orders"]:
        columns.append(tuple(map(str, (
            p["id"], p["mark_usd"], p["weight"], p["quantity"], p["sell"], p["buy_first"],
            p["after_first"], p["buy_second"], p["limit_second_usd"] or "-", p["final"],
        ))))
    widths = tuple(max(map(len, col)) for col in zip(*columns, strict=True))
    lines.extend(["", "Цены в USD за акцию, веса в долях базы, количества в целых акциях"])
    lines.extend("  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
                 .rstrip() for row in columns)
    cash = report["cash_usd"]
    lines.extend([
        "",
        f"Покупка 1 - списание {cash['first_debit']} USD",
        f"До зачисления к получению {cash['receivable']} USD, покупка 2 - "
        f"{report['second_before_full_credit']}",
        f"При полном зачислении и цене в лимите покупка 2 - "
        f"{report['second_after_full_credit_at_limit']}, "
        f"списание на пределе {cash['second_debit_at_limit']} USD",
    ])
    for key, label in (
        ("before_orders", "Доступная касса до подачи"),
        ("before_credit", "Касса до зачисления"),
        ("after_full_credit", "Касса после полного условного зачисления"),
        ("after_second_at_limit", "Остаток после покупки по лимиту"),
    ):
        interval = cash[key]
        lines.append(f"{label} от {interval['min']} до {interval['max']} USD")
    if report["second_markup_limit_bp"] is not None:
        lines.append(f"Надбавка к цене второй покупки не выше {report['second_markup_limit_bp']} б.п.")
    return "\n".join(lines)


def _unique(items):
    result = dict(items)
    feed.require(len(result) == len(items), "Повтор поля JSON")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", nargs="?", type=Path, help="Учебный JSON, по умолчанию пример")
    parser.add_argument("--mode", choices=feed.MODES, default="TARGET")
    parser.add_argument("--bp", type=int, choices=feed.BPS, default=feed.PRIMARY,
                        help="Предел независимой переоценки замороженных бумаг")
    parser.add_argument("--json", action="store_true", help="Вывести машиночитаемый отчет")
    args = parser.parse_args()
    try:
        document = (EXAMPLE if args.account is None else
                    json.loads(args.account.read_text(encoding="utf-8"), object_pairs_hook=_unique))
        report = quote(document, args.mode, args.bp)
    except OSError:
        report = {"status": "STOP", "reason": "Не удалось прочитать учебный JSON"}
    except (ValueError, KeyError, TypeError) as err:
        report = {"status": "STOP", "reason": str(err)}
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else display(report))
    return 2 if report["status"] == "STOP" else 0


if __name__ == "__main__":
    raise SystemExit(main())
