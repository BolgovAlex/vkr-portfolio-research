"""США, годовой счет R67. Просмотр опубликованных решений и последующих закрытий"""

import argparse
import json
import sys
from pathlib import Path
from decimal import Decimal
from fractions import Fraction as Q

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r179 import feed
from r179.results.sol_1 import api as orders
from r179.results.sol_2 import api as accounts
from r179.results.sol_3 import api as money
from r179.results.sol_4 import api as fills
from r179.results.astra import api as kelly


def signal(book, day):
    s = feed.snapshot(book, day)
    return dict(book=book, signal=day, opening=balance(s.opening), plan=orders.plan(s))


def balance(x):
    return {
        "date": x.date,
        "phase": feed.phase(x.date),
        **{
            k + "_usd": feed.fmt(getattr(x, k))
            for k in ("cash", "pending", "rights", "equity", "nav")
        },
    }


def report(p):
    plan = orders.plan(p.snap)
    execution = fills.execution(p)
    account = accounts.statement(p)
    flows = money.cashflows(p)
    feed.require(
        account["transitions"] == len(p.days) and not flows["residual_closes"],
        "движение денег",
    )
    feed.require(
        Q(plan["cash_usd"]) == p.snap.opening.cash and Q(plan["slack_usd"]) >= 0,
        "резерв",
    )
    feed.require(
        Q(execution["all"]["fee_usd"]) == sum(d.commission for d in p.days), "расходы"
    )
    by_id = {row["security"]: row for row in execution["rows"]}
    feed.require(
        len(by_id) == len(execution["rows"]) == plan["submitted"], "число подач"
    )
    holdings = {}
    for row in plan["rows"]:
        trade = by_id.pop(row["security"], None)
        feed.require((trade is not None) == bool(row["sent"]), "связь подачи")
        if trade:
            feed.require(row["sent"] == trade["order"], "количество подачи")
        size = row["held"] + (trade["fill"] if trade else 0)
        feed.require(size >= 0, "отрицательная позиция")
        if size:
            holdings[row["security"]] = size
    feed.require(not by_id, "неизвестная подача")
    for a, c in zip(account["rows"], flows["rows"], strict=True):
        feed.require(
            all(
                a[k] == c[k] for k in ("date", "cash_usd", "pending_usd", "rights_usd")
            ),
            "дата и остатки",
        )
    return dict(
        book=p.book,
        signal=p.signal,
        end=p.closing.date,
        phase=feed.phase(p.closing.date),
        plan=plan,
        execution=execution,
        positions_after_fills=holdings,
        cash=flows,
        account=account,
    )


def compare(pair, day=None):
    feed.require(pair in feed.PAIRS, "пара")
    periods = (day,) if day is not None else feed.SIGNALS
    return kelly.attribution(
        *(tuple(feed.period(b, s) for s in periods) for b in pair.split("-"))
    )


def close(book, day):
    feed.require(feed.SIGNALS[0] <= day <= feed.END, "дата вне периода")
    prev = max(d for d in feed.SIGNALS if d <= day)
    if day == prev:
        return balance(feed.snapshot(book, day).opening)
    p = feed.period(book, prev)
    feed.require(any(day == d.date for d in p.days), "нет закрытия")
    return accounts.asof(p, day)


def annual():
    a, b, c, d = (
        module.study()["annual"] for module in (orders, accounts, money, fills)
    )
    books = {}
    for key in feed.BOOKS:
        path = {k: v for k, v in b[key].items() if k != "rows"}
        books[key] = dict(plan=a[key], account=path, cash=c[key], execution=d[key])
    return dict(
        start=feed.SIGNALS[0],
        end=feed.END,
        phase=feed.phase(feed.END),
        books=books,
        pairs={pair: compare(pair) for pair in feed.PAIRS},
    )


def amount(x, n=2):
    if x is None:
        return "-"
    return f"{Decimal(x):,.{n}f}".replace(",", " ").replace(".", ",")


def show_balance(a):
    print(
        f"{a['date']}   NAV {amount(a['nav_usd'])}   акции {amount(a['equity_usd'])}   расчетные деньги {amount(a['cash_usd'])}"
    )
    print(
        f"             ожидаемая выручка {amount(a['pending_usd'])}   права {amount(a['rights_usd'])}"
    )


def show_pair(p):
    print(
        f"{p['pair']}    {p['start']} -> {p['end']}    {amount(p['change_usd'], 6)} USD    {amount(p['log_bp'])} лог б.п."
    )
    for k, label in (
        ("price", "Цена"),
        ("earned", "Права"),
        ("fee", "Комиссия"),
        ("unexplained", "Остаток"),
    ):
        print(
            f"  {label:<12} {amount(p['usd'][k], 6):>16} USD   {amount(p['bp'][k]):>10} лог б.п."
        )


def show_plan(p, trades=None, after=None):
    print(
        f"Резерв покупок {amount(p['reserve_usd'])}   запас {amount(p['slack_usd'])}   подач {p['submitted']}"
    )
    print(
        "Выпуск             Было    Цель   Подано    Отметка      Лимит"
        + ("    Исполнено      Цена    Комиссия  Остаток" if trades is not None else "")
    )
    for r in p["rows"]:
        if not (r["held"] or r["target"] or r["sent"]):
            continue
        line = f"{r['security']:<17}{r['held']:6}{r['target']:8}{r['sent']:9}{amount(r['mark_usd']):>11}{amount(r['limit_usd']):>11}"
        if trades is not None and r["sent"]:
            f = trades[r["security"]]
            line += f"{f['fill']:13}{amount(f['price_usd']):>10}{amount(f['fee_usd'], 6):>12}"
        if after is not None:
            line = f"{line:<97}{after.get(r['security'], 0):8}"
        print(line)


def render(args, r):
    print("США   Архив модели R67   USD   3 б.п. на сторону")
    if feed.phase(r.get("end", r.get("date", args.day))) == "PLAN_CLOSE_3":
        print("Сравнение с 12.06.2020 зависит от сценарных цен, прав и сроков")
    if args.mode == "year":
        for key, b in r["books"].items():
            print(
                f"{key}   NAV {amount(b['account']['closing']['nav_usd'])}   просадка {amount(Decimal(b['account']['drawdown_bp']) / 100)}%   комиссия {amount(b['execution']['all']['fee_usd'])}"
            )
        for p in r["pairs"].values():
            show_pair(p)
    elif args.mode == "compare":
        show_pair(r)
    elif args.mode == "close":
        print(args.key)
        show_balance(r)
    elif args.mode == "signal":
        print(f"{r['book']}   Решение на сигнале")
        show_balance(r["opening"])
        show_plan(r["plan"])
    else:
        f = r["execution"]["all"]
        print(f"{r['book']}   От решения к следующему остатку")
        show_balance(r["account"]["opening"])
        show_plan(
            r["plan"],
            {x["security"]: x for x in r["execution"]["rows"]},
            r["positions_after_fills"],
        )
        print(
            f"Исполнено строк {f['filled']}   отказов {f['rejected']}   комиссия {amount(f['fee_usd'], 6)}"
        )
        print(
            f"Отклонение от отметки {amount(f['gap_usd'])} USD, {amount(f['gap_bp'])} б.п.   плюс означает ухудшение"
        )
        print("Отклонение включает движение рынка, повторно из NAV его не вычитаем")
        print(
            f"Начислено {amount(r['cash']['earned_usd'], 6)}   изменение расчетных денег {amount(r['cash']['cash_change_usd'], 6)}"
        )
        show_balance(r["account"]["closing"])
    print("Условный учет, фактическое исполнение и момент доступности денег неизвестны")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "mode",
        choices=("year", "signal", "report", "close", "compare"),
        nargs="?",
        default="year",
    )
    parser.add_argument("key", nargs="?", help="книга H B M или пара B-H H-M B-M")
    parser.add_argument("day", nargs="?", help="дата ГГГГ-ММ-ДД")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        if args.mode == "year":
            feed.require(args.key is None, "для year ключ и дата не нужны")
            r = annual()
        elif args.mode == "compare":
            r = compare(args.key, args.day)
        else:
            feed.require(
                args.key in tuple(feed.BOOKS) and args.day is not None,
                "нужны книга и дата",
            )
            if args.mode == "signal":
                r = signal(args.key, args.day)
            elif args.mode == "close":
                r = close(args.key, args.day)
            else:
                r = report(feed.period(args.key, args.day))
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            render(args, r)
    except (ValueError, KeyError, OSError, ArithmeticError, TypeError):
        parser.error(
            "STOP - проверьте дату, книгу, комплект данных и согласованность расчета"
        )


if __name__ == "__main__":
    main()
