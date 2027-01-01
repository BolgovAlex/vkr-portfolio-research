"""План и отдельная ретроспектива одной книги R67 в целых акциях"""

import argparse, json, sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r203 import feed
from r203.feed import require
from r203.results.astra.api import loss
from r203.results.sol_1.api import allocation, intent
from r203.results.sol_2.api import bridge
from r203.results.sol_3.api import settlement
from r203.results.sol_4.api import execution


def agree(a, b, offset=0):
    return a["constant"] + offset == b["constant"] and a["coeff"] == b["coeff"]


def signal(p):
    terms = intent(p)
    return dict(
        id=p["id"],
        start=p["start"],
        cash=terms["cash"],
        target_reserve_lo=terms["known_target_reserve"],
        target_reserve=None
        if terms["unpriced_buy_limits"]
        else terms["known_target_reserve"],
        reserve=p["reserve"],
        slack=p["slack"],
        cut_count=terms["cut_count"],
        cut_notional=terms["cut_notional"],
        shortfall=terms["shortfall"],
        shortfall_lo=terms["shortfall_lo"],
        missing_limits=len(terms["unpriced_buy_limits"]),
    )


def report(c):
    info = signal(c)
    a, s, b, f, e = loss(c), allocation(c), bridge(c), settlement(c), execution(c)
    require(
        a["execution"]
        == b["execution"]
        == e["execution"]
        == e["price_gap"] + e["fees"],
        "исполнение",
    )
    require(
        agree(a["cut"], s["cut"])
        and agree(a["cut"], b["cut"])
        and agree(a["unfilled"], e["rejected"])
        and agree(a["unfilled"], b["rejected"]),
        "сокращение или отказ",
    )
    require(
        agree(a["submission"], e["submission"])
        and agree(a["total"], b["loss"])
        and agree(a["total"], b["reference"], c["final"]),
        "ориентир",
    )
    require(
        info["cash"] == f["cash_start"]
        and Q(info["shortfall_lo"])
        == Q(f["target_funding"]["at_signal"]["shortfall_lo"]),
        "касса",
    )
    require(
        f["cash_end"]
        == f["cash_start"] - f["buy_debit"] + f["settled_sales_net"] + f["paid_net"]
        and f["buy_debit"] <= info["reserve"] <= info["cash"],
        "оплата",
    )
    require(
        c["final"]
        == b["final"]
        == c["start"] + b["price_change"] + b["earned"] - e["fees"],
        "капитал",
    )
    sale = f["sale_settlement"]
    return dict(
        info,
        phase=c["phase"],
        execution_date=c["execution"],
        end=c["end"],
        price_gap=e["price_gap"],
        fees=e["fees"],
        execution=a["execution"],
        cut=a["cut"]["exact"],
        rejected=a["unfilled"]["exact"],
        total=a["total"]["exact"],
        reversal=a["reversal"],
        reversal_sent=a["submission_reversal"],
        reference=b["reference"]["exact"],
        final=c["final"],
        change=b["change"],
        opposite=b["strict_opposition"],
        buy_debit=f["buy_debit"],
        sale_net=f["sale_net"],
        settled_on=sale["first_date"],
        wait=sale["wait_sessions"],
        early_cover=f["target_funding"]["if_sale_net_available_at_signal"]["status"],
        cash_end=f["cash_end"],
        rights=f["rights"],
        missing_marks=len(a["total"]["coeff"]),
        formula={
            name: {"constant": y["constant"], "coeff": y["coeff"]}
            for name, y in (
                ("cut", a["cut"]),
                ("rejected", a["unfilled"]),
                ("total", a["total"]),
            )
        },
    )


def part(q, m, v):
    if not q:
        return 0
    return q * (v - m) if v is not None else None


def line(r):
    n, s, q = r["n"], r["sent"], r["q"]
    val = r["v"]
    return dict(
        r,
        execution=(q * (r["price"] - r["m"]) if q else 0) + r["fee"],
        cut=part(n - s, r["m"], val),
        rejected=part(s - q, r["m"], val),
    )


def inspect(key, later=False, issue=None):
    p = feed.plans().get(key)
    require(p and (issue is None or issue in p["positions"]), "решение")
    if later:
        c = feed.combine(p, feed.replies()[key], feed.endings()[key])
        data = report(c)
        if issue:
            data["position"] = next(
                line(r) for r in feed.lines(c) if r["security"] == issue
            )
    else:
        data = signal(p)
        if issue:
            data["position"] = dict(p["positions"][issue], security=issue)
    return data


def usd(x):
    if x is None:
        return "UNKNOWN"
    return f"{float(Q(x) / feed.USD):,.6f}".replace(",", " ").replace(".", ",")


def describe(r):
    gap = (
        usd(r["shortfall"])
        if r["shortfall"] is not None
        else "от " + usd(r["shortfall_lo"])
    )
    target = ("от " if r["missing_limits"] else "") + usd(r["target_reserve_lo"])
    out = [
        f"США   {r['id']}   |   условный счет в USD",
        f"Капитал {usd(r['start'])}   Касса {usd(r['cash'])}",
        f"Исходные покупки по лимитам с комиссией {target}   Без лимита строк {r['missing_limits']}",
        f"Резерв покупок {usd(r['reserve'])}   Свободно {usd(r['slack'])}",
        f"Сокращено до подачи акций {r['cut_count']}   Нехватка для исходных покупок {gap}",
    ]
    if "final" in r:
        out.append(f"\nК {r['end']}   |   {r['phase']}")
        for k, title in [
            ("execution", "Цена и комиссия"),
            ("cut", "Сокращение до подачи"),
            ("rejected", "Неисполненная подача"),
            ("total", "Потеря против цели"),
        ]:
            x = r[k]
            units = (
                ""
                if x is None
                else f"    {float(feed.bp(x, r['start'])):.3f}".replace(".", ",")
                + " б.п."
            )
            out.append(f"{title:<25} {usd(x):>17}{units}")
        out.extend(
            [
                f"Смена знака потери   {r['reversal']}   Пропуски цен с ненулевым весом   {r['missing_marks']}",
                f"Списано за покупки {usd(r['buy_debit'])}   Продажи к расчету {usd(r['sale_net'])}",
                f"Первое зачисление продаж {r['settled_on'] or 'нет продаж'}   Касса на конец {usd(r['cash_end'])}",
                f"Капитал на конец {usd(r['final'])}   Изменение {usd(r['change'])}",
                "Ориентир сохраняет начисления счета. Это оценка по ценам, без новых сделок",
            ]
        )
    if "position" in r:
        p = r["position"]
        out.append(
            f"{p['security']}   Было {p['held']}   Цель {p['target']}   Подано {p['sent']:+d}"
        )
        if "q" in p:
            out.append(
                f"Исполнено {p['q']:+d}   Цена {usd(p['price']) if p['q'] else 'нет сделки'}   Комиссия {usd(p['fee'])}"
            )
            out.append(
                f"Отклонение цены с комиссией {usd(p['execution'])}   Сокращение {usd(p['cut'])}   Отказ {usd(p['rejected'])}"
            )
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="vkr.py execution", description=__doc__)
    parser.add_argument("book", choices=feed.BOOKS)
    parser.add_argument("date", help="дата сигнала в формате ГГГГ-ММ-ДД")
    parser.add_argument("--issue", help="выпуск, например CUSIP.023135106")
    parser.add_argument(
        "--report",
        action="store_true",
        help="добавить сведения вплоть до конца периода",
    )
    parser.add_argument(
        "--json", action="store_true", help="точные суммы в миллионных USD"
    )
    args = parser.parse_args(argv)
    try:
        r = inspect(args.book + "/" + args.date, args.report, args.issue)
        print(json.dumps(r, ensure_ascii=False) if args.json else describe(r))
    except (ValueError, OSError, KeyError, TypeError, ArithmeticError):
        print("STOP - проверьте дату решения, выпуск и комплект R203", file=sys.stderr)
        return 2
    return 0
