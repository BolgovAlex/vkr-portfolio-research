"""Капитал и доступные деньги после продажи всех позиций"""

from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING, localcontext
import argparse, json
from pathlib import Path

RATES = (0, 3, 5, 10, 25, 50)
SLIPS = (0, 1, 5, 10, 25, 50, 100)
POSITION = {
    "NO_LEAD": "преимущества нет",
    "BETWEEN": "выше нуля и ниже 0,5%",
    "AT_OR_ABOVE_CAP": "от 0,5%",
    "UNKNOWN": "положение неизвестно",
}
LIMIT = {"PASS": "соблюден", "FAIL": "превышен", "UNKNOWN": "не установлен"}


def number(v, how, n=2):
    return f"{D(v).quantize(D(1).scaleb(-n), rounding=how):,f}".replace(
        ",", " "
    ).replace(".", ",")


def span(b, n=2):
    a = number(b["low"], ROUND_FLOOR, n)
    z = number(b["high"], ROUND_CEILING, n)
    return a if a == z else f"от {a} до {z}"


def available(leg, rate, slip, received, target):
    """Доступность в одном сценарии поступления на исходных концах капитала"""
    with localcontext() as ctx:
        ctx.prec = 55
        p = D(received)
        if not (p.is_finite() and 0 <= p <= 100 and target in (50, 80, 100)):
            raise ValueError("сценарий вывода")
        v = D(leg["nav3_usd"])
        c = D(leg["cash3_usd"])
        if not (0 <= c <= v and v > 0):
            raise ValueError("касса")
        due = (v - c) * (10000 - rate) * (10000 - slip) / D(100000000)
        now = c + p * due / 100
        need = v * target / 100
        missing = max(D(0), need - now)

        def amount(x):
            return {
                k: format(D(leg["nav_usd"][k]) * x / v, "f") for k in ("low", "high")
            }

        return dict(
            available_usd=amount(now),
            requested_usd=amount(need),
            short_usd=amount(missing),
            status="AVAILABLE"
            if now >= need
            else ("IMPOSSIBLE" if need > c + due else "PENDING"),
        )


def choose(rows, pair, rate, slip, flat, received, target):
    period = "FLAT" if flat else "STRICT"
    (row,) = [
        r
        for r in rows
        if (r["period"], r["pair"], r["fee_bp"], r["slip_bp"])
        == (period, pair, rate, slip)
    ]
    return dict(
        row,
        received_pct=str(received),
        withdraw_pct=target,
        withdrawal={
            side: available(row[side], rate, slip, received, target)
            for side in ("left", "right")
        },
    )


def describe(r):
    lines = [
        f"США   {r['pair']}   {r['period']}   31.12.1996 - {'.'.join(r['end'].split('-')[::-1])}   {r['months']} мес.",
        "H - Келли, M - Марковиц R131, B - Келли с бустингом, E - равные веса",
        "На каждом счете по 100 000 USD на старте, доли после затрат фиксированы",
        (
            "Включает подстановки нулевого изменения цены"
            if r["period"] == "FLAT"
            else "До первой подстановки в открытой позиции"
        ),
        f"Комиссия {r['fee_bp']} б.п. на сторону, ухудшение цены последней продажи {r['slip_bp']} б.п.",
        f"Поступило по условию {r['received_pct'].replace('.', ',')}% чистой выручки, цель вывода {r['withdraw_pct']}% оценки до продажи",
    ]
    for side in ("left", "right"):
        leg = r[side]
        q = r["withdrawal"][side]
        lines.extend(["", f"{leg['book']}   USD"])
        for k, title in (
            ("nav_usd", "Оценка до продажи"),
            ("loss_usd", "Стоимость выхода"),
            ("cash_usd", "Прежняя касса"),
            ("due_usd", "Чистая выручка"),
            ("after_usd", "Итого при полном расчете"),
        ):
            lines.append(f"  {title}   {span(leg[k])}")
        lines.extend(
            [
                f"  Доступно по условию   {span(q['available_usd'])}",
                f"  Для вывода нужно   {span(q['requested_usd'])}",
            ]
        )
        if q["status"] == "AVAILABLE":
            lines.append("  Суммы хватает")
        else:
            lines.append("  Недостает   " + span(q["short_usd"]))
            if q["status"] == "IMPOSSIBLE":
                lines.append("  Не хватит даже при полном поступлении")
            else:
                share = leg["withdrawals"][str(r["withdraw_pct"])]["required_fraction"]
                lines.append(
                    "  Для вывода достаточно получить "
                    + number(D(share) * 100, ROUND_CEILING, 4)
                    + "% чистой выручки"
                )
    lines.extend(
        [
            "",
            f"Разность итогов после полного расчета   {span(r['difference_usd'])} USD",
            f"Относительный рост за год   {span(r['year_pct'], 4)}%   {POSITION[r['position']]}",
            f"Лимит разности оборота {LIMIT[r['turn_status']]}, просадки {LIMIT[r['dd_status']]}",
            *(
                [
                    f"При разных ухудшениях цен от 0 до {r['slip_bp']} б.п.   {span(r['independent_usd'])} USD",
                ]
                if r["slip_bp"]
                else []
            ),
            "Фактические цены исполнения, срок расчета и доступность выручки неизвестны",
        ]
    )
    return "\n".join(lines)


def main(args):
    p = argparse.ArgumentParser(prog="vkr.py exit", description=__doc__)
    p.add_argument("pair", choices=("H-M", "B-H", "H-E"))
    p.add_argument(
        "--bp", type=int, choices=RATES, default=10, help="комиссия на сторону, б.п."
    )
    p.add_argument(
        "--slip", type=int, choices=SLIPS, default=0, help="ухудшение цены выхода, б.п."
    )
    p.add_argument(
        "--received", default="0", help="полученный процент чистой выручки от 0 до 100"
    )
    p.add_argument(
        "--withdraw",
        type=int,
        choices=(50, 80, 100),
        default=80,
        help="цель в процентах исходной оценки",
    )
    p.add_argument("--flat", action="store_true", help="добавить условные 30 месяцев")
    p.add_argument("--json", action="store_true")
    x = p.parse_args(args)
    try:
        rows = json.loads((Path(__file__).parent / "output/data.json").read_bytes())[
            "rows"
        ]
        received = D(x.received.replace(",", "."))
        if not received.is_finite() or received.as_tuple().exponent < -12:
            raise ValueError
        r = choose(rows, x.pair, x.bp, x.slip, x.flat, received, x.withdraw)
        print(json.dumps(r, ensure_ascii=False) if x.json else describe(r))
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        p.error("STOP - проверьте процент поступления и файлы R213")
    return 0
