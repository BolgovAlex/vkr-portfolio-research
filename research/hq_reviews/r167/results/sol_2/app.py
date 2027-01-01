"""Локальная проверка встречных заявок на вымышленном счете"""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import feed, payment


EXAMPLE = {
    "currency": "USD",
    "rho_pct": 0,
    "saved_usd": "18",
    "books": [
        {
            "cash": "20", "exit_gross": "900",
            "positions": {
                "TEST_X": {"old": "0", "target": "90"},
                "TEST_Y": {"old": "80", "target": "60"},
            },
        },
        {
            "cash": "20", "exit_gross": "880",
            "positions": {
                "TEST_X": {"old": "100", "target": "0"},
                "TEST_Y": {"old": "0", "target": "94"},
            },
        },
    ],
}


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


def _book(source, keys):
    cash = _decimal(source["cash"], "cash")
    o = _decimal(source["exit_gross"], "exit_gross")
    positions = source["positions"]
    empty = {"old": "0", "target": "0"}
    old = tuple(_decimal(positions.get(k, empty)["old"], "old") for k in keys)
    target = tuple(_decimal(positions.get(k, empty)["target"], "target") for k in keys)
    nav = cash + o + sum(old, feed.ZERO)
    feed.require(nav > 0, "Капитал книги должен быть положительным")
    answer = feed.book(nav, (x / nav for x in old), (x / nav for x in target), o / nav)
    feed.require(answer["C"] == cash, "Сверка подтвержденной кассы")
    return answer


def quote(document):
    """Проверка одного пакета при заданном зачете, с раздельным учетом K"""
    feed.require(isinstance(document, dict) and document.get("currency") == "USD",
                 "Требуется учебный счет в USD")
    pct = document["rho_pct"]
    feed.require(type(pct) is int and pct in feed.GRID, "Зачет должен быть процентом из сетки")
    saved = _decimal(document["saved_usd"], "saved_usd")
    sources = document["books"]
    feed.require(isinstance(sources, list) and len(sources) == 2, "Нужны две книги владельца")
    feed.require(all(isinstance(x["positions"], dict) for x in sources), "positions по общим ключам")
    keys = sorted({key for x in sources for key in x["positions"]})
    feed.require(all(key.strip() and key.isprintable() for key in keys), "Имена позиций")
    a, b = (_book(source, keys) for source in sources)
    pair = feed.merge(a, b, feed.HALF, saved)
    rho = Fraction(pct, 100)
    check = feed.gaps(a, b, pair, rho)
    net = payment(pair["P"], pair["S"], pair["C"] + saved, rho)
    feed.require(check["NET"] == -net.after_purchase, "Сверка доступной оплаты")
    result = {
        "scope": "TEST",
        "status": "PAID_IN_MODEL" if net.funded else "STOP",
        "rho_pct": pct,
        "mode_status": {k: "READY" if v <= feed.EPS else "STOP" for k, v in check.items()},
        "cash_before_saved_usd": _text(pair["C"]),
        "saved_before_usd": _text(saved),
        "cash_with_saved_usd": _text(pair["C"] + saved),
        "credited_sales_usd": _text(net.credited),
        "purchase_debit_usd": _text(net.debit),
    }
    if not net.funded:
        result.update(
            shortage_usd=_text(-net.after_purchase),
            saving_posted_usd="0",
        )
        return result

    result.update(
        orders=[{"id": k, "side": "BUY" if d > 0 else "SELL", "nominal_usd": _text(abs(d))}
                for k, d in zip(keys, pair["d"], strict=True) if d],
        exit_without_key_usd=_text(pair["E"]),
        receivable_usd=_text(net.receivable),
        cash_after_purchase_usd=_text(net.after_purchase),
        cash_after_full_settlement_usd=_text(net.after_settlement),
        saving_posted_usd=_text(pair["saving"]),
        saved_in_next_cash_usd=_text(saved + pair["saving"]),
    )
    return result


def display(report):
    if "reason" in report:
        return "STOP - " + report["reason"]
    lines = [
        f"Учебный сигнал одного владельца - {report['status']}, зачет {report['rho_pct']}%",
        "  ".join(f"{mode} {status}" for mode, status in report["mode_status"].items()),
        f"Общая касса {report['cash_before_saved_usd']} USD, "
        f"прежняя экономия {report['saved_before_usd']} USD, "
        f"доступно до зачета {report['cash_with_saved_usd']} USD",
        f"Модельный зачет выручки {report['credited_sales_usd']} USD, "
        f"требуется на покупки {report['purchase_debit_usd']} USD",
    ]
    if report["status"] == "STOP":
        lines.append(f"Нехватка {report['shortage_usd']} USD, пакет остановлен до списания")
        return "\n".join(lines)
    lines.extend(["", "Внешние поручения по модели"])
    lines.extend(f"{p['side']}  {p['id']}  {p['nominal_usd']} USD" for p in report["orders"])
    lines.extend([
        f"Выходы без ключа {report['exit_without_key_usd']} USD",
        f"Модельный остаток сразу после оплаты {report['cash_after_purchase_usd']} USD",
        f"Выручка к поступлению {report['receivable_usd']} USD",
        f"Касса при полном зачислении {report['cash_after_full_settlement_usd']} USD",
        f"Экономия на этом сигнале {report['saving_posted_usd']} USD",
        f"В кассе следующего сигнала уже учтена экономия {report['saved_in_next_cash_usd']} USD",
    ])
    return "\n".join(lines)


def _unique(items):
    result = dict(items)
    feed.require(len(result) == len(items), "Повтор поля JSON")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account", nargs="?", type=Path, help="Учебный JSON, по умолчанию пример")
    parser.add_argument("--json", action="store_true", help="Машиночитаемый отчет")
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
