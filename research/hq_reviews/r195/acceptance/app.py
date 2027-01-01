"""Как вернуть учебный счет в пределы риска. Только расчет, без записи в счет"""

import argparse
from decimal import Decimal as D, localcontext
from fractions import Fraction
import json
from pathlib import Path
import sys

from r195 import feed
from r195.feed import require
from r195.results.astra.api import repair
from r195.results.sol_1.api import frontier
from r195.results.sol_2.api import project
from r195.results.sol_3.api import funding
from r195.results.sol_4.api import cushion


def evaluate(s, rule, bp, sold, deposit):
    flow = project(s, rule, bp, sold, deposit)
    money = funding(s, rule, bp, sold)
    stress = cushion(s, rule, bp, sold, deposit)
    require(
        flow["status"] == "PASS"
        and stress["status"] != "UNKNOWN"
        and money["status"] != "UNKNOWN",
        "расчет",
        "UNKNOWN",
    )
    require(
        flow["residual"] == 0
        and flow["cash"] == s["cash"] + deposit
        and money["nav"] + deposit == flow["nav"],
        "остаток",
    )
    require(
        all(
            flow[k] == stress[k]
            for k in (
                "nav",
                "sale_claim",
                "fee",
                "slippage",
                "margin10_x10",
                "margin80_x10",
                "exit_ok",
            )
        ),
        "деньги и риски",
    )
    require(
        (money["deposit"] <= deposit) == (stress["status"] == "PASS")
        and money["exit_ok"] == flow["exit_ok"],
        "лимиты",
    )
    return dict(
        sells=sold,
        deposit=deposit,
        **flow,
        radius=Fraction(**stress["radius_exact"]) if stress["radius_exact"] else None,
        binding=stress["binding"],
        minimum_deposit=money["deposit"],
        loss_at_zero_deposit=money["loss"],
    )


def diagnose(s, rule, bp):
    target = repair(s, rule, bp)
    sale = target["sells"]
    full = evaluate(s, rule, bp, sale, 0)
    require(
        full["admissible"] == (target["status"] == "PASS")
        and full["nav"] == target["nav"],
        "продажи",
    )
    half = {k: q // 2 for k, q in sale.items() if q >= 2}
    none = evaluate(s, rule, bp, {}, 0)
    limit = frontier(s, rule, bp)
    choices = []
    if limit["status"] == "PASS":
        require(
            limit["points"][0]["deposit"] == 0 and limit["points"][0]["sells"] == sale,
            "первый выбор",
        )
        for pt in limit["points"]:
            row = (
                full
                if pt["deposit"] == 0
                else evaluate(s, rule, bp, pt["sells"], pt["deposit"])
            )
            require(
                row["minimum_deposit"] == pt["deposit"]
                and row["admissible"]
                and row["turnover"] == pt["turnover"],
                "граница взноса",
            )
            choices.append(
                {
                    k: row[k]
                    for k in (
                        "deposit",
                        "sells",
                        "turnover",
                        "fee",
                        "slippage",
                        "radius",
                        "binding",
                    )
                }
            )
    return dict(
        status=target["status"],
        rule=rule,
        bp=bp,
        capital=s["nav"],
        step=s["step"],
        inactive=sorted(s["old"].keys() - set(s["active"])),
        over=sorted(
            k
            for k, q in s["old"].items()
            if 10 * q * s["marks"][k] * feed.CENT > s["nav"]
        ),
        total_breach=not none["total_ok"],
        full=full,
        half=evaluate(s, rule, bp, half, 0),
        none=none,
        alternatives=choices,
        frontier_status=limit["status"],
        frontier_reason=limit.get("reason"),
    )


def usd(micro):
    return f"{micro // feed.USD},{micro % feed.USD:06d}"


def ratio(x, digits=6):
    if x is None:
        return "н/д"
    with localcontext() as ctx:
        ctx.prec = 48
        dec = D(x.numerator) / D(x.denominator)
        return format(dec, f".{digits}f").replace(".", ",")


def percent(x):
    return "н/д" if x is None else ratio(x * 100) + "%"


def label(row):
    failed = [
        name
        for key, name in (
            ("issue_ok", "10%"),
            ("total_ok", "80%"),
            ("exit_ok", "выход"),
        )
        if not row[key]
    ]
    return "не выполнено - " + ", ".join(failed) if failed else "условия выполнены"


def render(report):
    f = report["full"]
    out = [
        "TEST  /  Восстановление лимитов  /  Шаг " + str(report["step"]),
        "Расчет в USD. Счет не изменен. Заявки не отправлены",
        "Капитал "
        + usd(report["capital"])
        + ", касса "
        + usd(f["cash"])
        + ", старые требования "
        + usd(f["old_claims"]),
        "Лимит выпуска 10% превышен - " + (", ".join(report["over"]) or "нет"),
        "Доля акций выше 80% - " + ("да" if report["total_breach"] else "нет"),
        "Вне активного списка - " + (", ".join(report["inactive"]) or "нет"),
        "Условия - "
        + (
            "лимиты и выход из неактивных"
            if report["rule"] == "exit"
            else "только лимиты"
        ),
        "",
        f"Без взноса при уступке до {report['bp']} б.п. ({ratio(Fraction(report['bp'], 100), 2)}%)",
    ]
    if report["status"] == "ISSUE_ONLY":
        out.append(
            "ВНИМАНИЕ - установлен только минимум по выпускам. Достаточный план по всем лимитам неизвестен"
        )
    if not f["rows"]:
        out.append("Для лимита выпуска и выбранного правила продажи не требуются")
    for line in f["rows"]:
        out.append(
            f"{line['name']}  продать {line['quantity']} шт. по {usd(line['price_cents'] * feed.CENT)}  останется {line['remaining']} шт."
        )
    out.extend(
        [
            "Комиссия "
            + usd(f["fee"])
            + ", уступка "
            + usd(f["slippage"])
            + (
                " (" + ratio(f["slippage_pct"]) + "% оборота)"
                if f["turnover"]
                else " (оборота нет)"
            ),
            "После исполнения капитал "
            + usd(f["nav"])
            + ", новое требование "
            + usd(f["sale_claim"])
            + ", доступно "
            + usd(f["cash"]),
            "Уступка учтена по расчетной цене. Возможность исполнения неизвестна",
            "",
        ]
    )
    for key, title in (
        ("full", "Полное"),
        ("half", "Половина вниз по строкам"),
        ("none", "Без исполнения"),
    ):
        row = report[key]
        out.append(f"{title} - {label(row)}")
    if report["alternatives"]:
        out.append(
            "\nНовый взнос  /  продажи по отметкам  /  запас переоценки  /  количества"
        )
        for item in report["alternatives"]:
            positions = (
                ", ".join(f"{k} × {q}" for k, q in item["sells"].items())
                or "без продаж"
            )
            out.append(
                "  /  ".join(
                    (
                        usd(item["deposit"]),
                        usd(item["turnover"]),
                        percent(item["radius"]),
                        positions,
                    )
                )
            )
        out.append(
            "Запас - допустимое изменение каждой цены остатка в обе стороны после исполнения"
        )
    else:
        out.append(
            "При исходной доле выше 80% полный выбор между взносом и продажами неизвестен"
        )
        if f["radius"] is not None:
            out.append(
                "Запас переоценки после указанных продаж без взноса - "
                + percent(f["radius"])
            )
        else:
            out.append(
                "После указанных продаж для двух лимитов дополнительно нужен взнос "
                + usd(f["minimum_deposit"])
            )
        if f["sells"] and report["none"]["exit_ok"]:
            out.append(
                "Без продаж для двух лимитов нужен взнос "
                + usd(report["none"]["minimum_deposit"])
            )
    out.append(
        "Погашение старых требований переносит их в кассу без изменения капитала"
    )
    return "\n".join(out)


def encode(value):
    if isinstance(value, Fraction):
        return ratio(value, 18).replace(",", ".")
    raise TypeError


def main(argv):
    p = argparse.ArgumentParser(description=__doc__, prog="manage_portfolio.py repair")
    p.add_argument(
        "--book",
        type=Path,
        required=True,
        help="сохраненный счет TEST-184, например closed/next.json",
    )
    p.add_argument(
        "--rule",
        choices=feed.RULES,
        default="caps",
        help="caps - лимиты, exit - также выход из неактивных",
    )
    p.add_argument(
        "--bp", type=int, default=10, help="максимальная уступка в б.п. от 0 до 9999"
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="вывести суммы в миллионных USD и цены в центах",
    )
    args = p.parse_args(argv)
    try:
        s = feed.from_book(feed.account.read(args.book))
        report = diagnose(s, args.rule, args.bp)
        print(
            json.dumps(report, ensure_ascii=False, indent=2, default=encode)
            if args.json
            else render(report)
        )
    except ValueError as exc:
        msg = str(exc)
        sys.exit(
            msg if msg.startswith(("STOP ", "UNKNOWN ")) else "STOP - формат документа"
        )
    except (OSError, KeyError, TypeError, RecursionError, ArithmeticError):
        sys.exit("STOP - вход учебного счета")
