"""Ценовой бюджет на сигнале и совместимость с сохраненными сделками США"""

import argparse, json, sys
from fractions import Fraction
from decimal import Decimal
from r205 import feed
from r205.results.sol_1.api import risk
from r205.results.sol_2.api import ticket, report, render
from r205.results.sol_3.api import funding


def plan(p, b):
    if b is None:
        b = risk(p, 0)["max_budget"]
    feed.require(b is not None, "неизвестен предел счета")
    solution = ticket(p, b)
    protection = risk(p, b)
    money = funding(p, b)
    feed.require(
        all(solution[n] == money[n] for n in ("reserve", "released", "slack")), "резерв"
    )
    return dict(
        **solution,
        risk={
            k: protection[k] for k in ("worst", "worst_bp", "meets_25", "max_budget")
        },
    )


def budget(key, b=100, after=False):
    p = feed.plans().get(key)
    feed.require(p is not None, "нет такого решения в архиве")
    decision = plan(p, b)
    if not after:
        return decision
    r = feed.replies()[key]
    result = report(p, r, decision["budget_bp"])
    return dict(**result, risk=decision["risk"])


def text(row, issue=None):
    feed.require(
        issue is None or issue in row["orders"], "выпуск не подавался в этом пакете"
    )
    body = render(row, issue)
    a = row["risk"]
    status = "да" if a["meets_25"] else "нет"
    value = format(Decimal(a["worst"]) / feed.USD, ".6f").replace(".", ",")
    bp = format(float(Fraction(a["worst_bp"])), ".3f").replace(".", ",")
    lines = [
        body,
        f"Весь пакет до торгов. Максимум затрат {value} USD ({bp} б.п. начального NAV)",
        f"Гарантия до 25 б.п. NAV при выбранном бюджете - {status}",
        f"Для такой гарантии предел на заявку в этом пакете до {a['max_budget']} б.п.",
        "Ценовые отклонения и комиссия 3 б.п. Не учитывается переоценка остатка",
    ]
    if row["stage"] == "EXECUTION":
        lines.append(
            "Сопоставление с ценами архива. Исполнение по измененному лимиту неизвестно"
        )
    return "\n".join(lines)


def main(args):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", choices=feed.BOOKS)
    p.add_argument("date", metavar="ГГГГ-ММ-ДД")
    g = p.add_mutually_exclusive_group()
    g.add_argument(
        "--bp",
        default=100,
        type=int,
        help="Целые б.п. от цены сигнала, от 0 до 10000, по умолчанию 100",
    )
    g.add_argument(
        "--nav25",
        action="store_true",
        help="Максимальный целый предел каждой заявки в рамках 25 б.п. NAV всего пакета",
    )
    p.add_argument("--issue", metavar="CUSIP.КОД")
    p.add_argument("--report", action="store_true", help="Открыть сохраненные ответы")
    p.add_argument(
        "--json", action="store_true", help="Цены в центах, суммы в миллионных USD"
    )
    opt = p.parse_args(args)
    try:
        feed.require(0 <= opt.bp <= 10000, "бюджет вне диапазона")
        result = budget(
            opt.model + "/" + opt.date, None if opt.nav25 else opt.bp, opt.report
        )
        body = text(result, opt.issue)
        if opt.issue:
            result["orders"] = {opt.issue: result["orders"][opt.issue]}
        print(json.dumps(result, ensure_ascii=False, indent=2) if opt.json else body)
    except (ValueError, TypeError, OSError, KeyError) as e:
        print(f"Расчет остановлен - {e}", file=sys.stderr)
        return 2
    return 0
