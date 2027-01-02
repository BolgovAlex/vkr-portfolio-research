"""Стресс исполнения на сохраненных количествах R67, без новых сделок"""

import argparse, json, sys
from fractions import Fraction
from decimal import Decimal
from r209 import feed
from r209.feed import require
from r209.results.sol_2.api import stress, render

WINDOW = {"all": feed.ALL, "early": feed.EARLY, "scenario": feed.LATE}


def audit(c, bp, steps):
    books = (c["left"], c["right"])
    timeline = {b: {} for b in books}
    for key, t in steps.items():
        g = c["groups"][key]
        require(type(t) is int and 0 <= t <= feed.ticks(g, bp), "ценовой предел")
        when = feed.due(g)
        require(when is not None and when >= g["date"], "доступность денег")
        for book in books:
            charges = timeline[book]
            charges[when] = (
                charges.get(when, 0) + g["qty"].get(book, 0) * feed.unit(g) * t
            )
    cash = {}
    for b in books:
        reserve = {}
        for s in c["signals"][b]:
            date = s["signal"]
            extra = sum(v for d, v in timeline[b].items() if d <= date)
            reserve[date] = s["slack"] - extra
        failures = [d for d, v in reserve.items() if v < 0]
        cash[b] = dict(
            min_signal=min(reserve, key=reserve.get),
            min_slack=min(reserve.values()),
            first_short=min(failures, default=None),
            short_count=len(failures),
            reserves=reserve,
        )
    extra = {b: sum(timeline[b].values()) for b in books}
    remaining = c["delta"] - extra[books[0]] + extra[books[1]]
    return dict(
        cash=cash, extra=extra, margin=remaining * c["direction"], remaining=remaining
    )


def assess(c, bp):
    r = stress(c, bp)
    require(r["status"] in ("PASS", "FAIL"), "неизвестная граница")
    extreme = audit(c, bp, r["steps"])
    require(
        extreme["margin"] == r["margin"] and extreme["extra"] == r["extra"],
        "край интервала",
    )
    # Для кассы одновременное максимальное ухудшение всех цен дает точный минимум
    all_groups = {key: feed.ticks(g, bp) for key, g in c["groups"].items()}
    cash = audit(c, bp, all_groups)["cash"]
    ok = all(row["min_slack"] >= 0 for row in cash.values())
    return dict(
        price=r,
        cash=cash,
        price_case_cash=extreme["cash"],
        funded_everywhere=ok,
        both=ok and r["margin"] > 0,
    )


def money(amount):
    return (
        f"{Decimal(amount) / feed.USD:+,.6f}".replace(",", " ").replace(".", ",")
        + " USD"
    )


def describe(result):
    z = result["price"]
    lines = [
        "США, R67. Разность приростов без ограничения кассы, слева минус справа",
        render(z),
        "Минимум денег после резерва для исходных подач при любых разрешенных сдвигах",
    ]
    for book, row in result["cash"].items():
        extra = (
            f"первый возможный дефицит {row['first_short']}, сигналов с риском {row['short_count']}"
            if row["first_short"]
            else "хватает на все подачи"
        )
        lines.append(
            f"{book} на {row['min_signal']} {money(row['min_slack'])}, {extra}"
        )
    lines.append(
        "Знак разницы и деньги на все подачи одновременно гарантированы"
        if result["both"]
        else "Одновременной гарантии знака и наличия денег нет"
    )
    if any(v["min_slack"] < 0 for v in result["price_case_cash"].values()):
        lines.append(
            "Набору с наихудшей разницей не хватает денег для части исходных подач"
        )
    lines.append(
        "Количество и лимиты неизменны. С 12.06.2020 есть сценарные данные. Это условная оценка расходов"
    )
    return "\n".join(lines)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "pair",
        choices=feed.PAIRS,
        help="B - Келли с бустингом, H - исторический Келли, M - Марковиц",
    )
    cli.add_argument(
        "--window",
        choices=tuple(WINDOW),
        default="all",
        help="early по 11 июня, scenario с 12 июня, all за год",
    )
    cli.add_argument(
        "--bp",
        default="10",
        help="Дополнительное ухудшение от цены сделки в базисных пунктах, 10 означает 0,10%%",
    )
    cli.add_argument("--json", action="store_true")
    args = cli.parse_args(argv)
    try:
        bp = Fraction(args.bp.replace(",", "."))
        require(bp >= 0, "отрицательная ставка")
        c = feed.case(feed.load(), args.pair, WINDOW[args.window])
        result = assess(c, bp)
        print(json.dumps(result, ensure_ascii=False) if args.json else describe(result))
        return 0
    except (ValueError, TypeError, KeyError, OSError, ArithmeticError) as err:
        print("Невозможно оценить заданную ставку", err, file=sys.stderr)
        return 2
