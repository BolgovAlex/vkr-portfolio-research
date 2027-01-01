"""Денежное покрытие независимых входов в целые позиции"""

import argparse
from decimal import Decimal as D
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r182 import feed
from r182.results.astra.api import frontier
from r182.results.sol_1.api import phases
from r182.results.sol_2.api import scale
from r182.results.sol_3.api import cash
from r182.results.sol_4.api import priority

NAMES = {
    "H": "Келли по истории",
    "B": "Келли с бустингом",
    "M": "Марковиц",
    "E": "Равные доли",
}
LABELS = {
    "C": "Перенос проверен в модели",
    "P": "Нет цены",
    "U": "Перенос не подтвержден или конец окна",
    "Z": "Не хватает на одну акцию",
    "R": "Остаток после покупки целых акций",
}


def report(b, budget):
    display = scale(b, budget)
    feed.require(
        sum(map(Q, display["parts_usd"].values())) + Q(display["balance_usd"])
        == Q(display["budget_usd"]),
        "Сумма статей",
    )
    by_phase = phases(b)
    views = {}
    for name in feed.SCOPES:
        cashflow = cash(b, name)
        counts = priority(b, name)
        scope = b.scopes[name]
        feed.require(cashflow["n"] == counts["n"] == scope.n, "Разный охват")
        if name != "ALL":
            phase = by_phase[name]
            feed.require(
                phase["n"] == scope.n
                and D(phase["c_high_pct"]) <= D(phase["nominal_pct"]) + feed.PP,
                "Граница фазы",
            )
        views[name] = dict(
            cash_per_100k_nav=cashflow, priority=counts, phase=by_phase.get(name)
        )
    goals = {str(t): frontier(b, t) for t in feed.LEVELS}
    for v in goals.values():
        feed.require(D(v["best_pct"]) <= D(v["price_only_pct"]), "Порядок сценариев")
        feed.require(
            D(v["price_only_ceiling_pct"]) == b.parts["C"] + b.parts["P"],
            "Верхняя граница по цене",
        )
    return dict(
        book=b.key,
        inputs=b.scopes["ALL"].n,
        pct_assigned={k: str(b.parts[k]) for k in LABELS},
        scaled=display,
        scopes=views,
        goals=goals,
        known_execution="UNKNOWN",
        available_cash="UNKNOWN",
        continuous_shares="STOP",
    )


def render(value, digits=2):
    return f"{D(value):,.{digits}f}".replace(",", " ").replace(".", ",")


def summary(reports, target):
    print("Охват по сумме назначений, %    137 отдельных входов на книгу")
    print("Книга    Перенос     Нет цены    Ниже акции    Максимум без U")
    for v in reports:
        p = v["pct_assigned"]
        cap = v["goals"][str(target)]["price_only_ceiling_pct"]
        print(
            f"{v['book']:5} {render(p['C']):>10} {render(p['P']):>12} {render(p['Z'], 6):>13} {render(cap):>18}"
        )
    print(f"Для охвата {target}% нужен перенос следующей доли бюджета без цены")
    print("Книга     С полным зачетом U     Без зачета U")
    for v in reports:
        t = v["goals"][str(target)]
        print(
            f"{v['book']:5} {render(t['best_pct']):>20}% {render(t['price_only_pct']):>15}%"
        )
    print(
        "U включает неподтвержденный перенос и конец окна. Полный зачет лишь верхняя оценка"
    )
    print("Выше 100% - недостижимо. Нужна цена с покупкой и подтвержденным переносом")


def detail(v, scope):
    x = v["scaled"]
    print(f"{v['book']}   {NAMES[v['book']]}   137 независимых входов")
    print(f"На {render(x['budget_usd'])} USD назначений, приблизительно")
    for key, label in LABELS.items():
        usd = x["parts_usd"][key]
        mark = "*" if D(usd) == 0 and D(v["pct_assigned"][key]) > 0 else ""
        print(f"{label:<42}{render(usd):>17}{mark}")
    print(
        f"Разность из-за округления {render(x['balance_usd'])} USD, комиссия отдельно {render(x['fee_usd'])} USD"
    )
    if any(D(x["parts_usd"][k]) == 0 and D(v["pct_assigned"][k]) > 0 for k in LABELS):
        print("* Положительная доля после округления до цента отображается как ноль")
    s = v["scopes"][scope]
    c = s["cash_per_100k_nav"]
    p = s["priority"]
    print(
        f"Отдельный расчет на 100 000 USD входящего капитала   {scope}   входов {c['n']}"
    )
    if s["phase"]:
        phase = s["phase"]
        print(
            f"Оценка переноса в % назначений группы от {render(phase['c_low_pct'], 6)} до {render(phase['c_high_pct'], 6)}"
        )
    print(
        f"Назначено {render(c['assigned_usd'])} USD, резерв после покупки {render(c['reserve_usd'])} USD"
    )
    print(
        f"Без цены {p['missing']} из {p['targets']} целей, в резерв не включено {render(c['missing_usd'])} USD"
    )
    print("Масштаб не меняет количества. Реальная доступность денег неизвестна")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--book", choices=list(feed.BOOKS), help="H, B, M или E для подробного разбора"
    )
    parser.add_argument(
        "--budget", help="USD назначений для пересчета масштаба всех 137 входов"
    )
    parser.add_argument(
        "--scope",
        choices=feed.SCOPES,
        help="Группа входящего капитала для отдельного расчета на 100 000 USD",
    )
    parser.add_argument(
        "--target", type=int, choices=feed.LEVELS, help="Ориентир сводки в процентах"
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.book is None and (args.budget is not None or args.scope):
        parser.error("Для масштаба или группы укажите --book")
    if args.target and (args.book or args.json):
        parser.error("--target применяется только к текстовой сводке")
    if args.json and args.scope:
        parser.error("В JSON уже выведены все группы")
    try:
        reports = [
            report(b, "100000.00" if args.budget is None else args.budget)
            for b in feed.cases()
            if not args.book or b.key == args.book
        ]
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        parser.error(
            "STOP - проверьте опись и положительную сумму в USD с точностью до цента"
        )
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, allow_nan=False))
    elif args.book:
        detail(reports[0], args.scope or "ALL")
    else:
        summary(reports, args.target or 99)


if __name__ == "__main__":
    main()
