"""Сравнение портфелей США по опубликованным итогам на долях"""

from pathlib import Path
import argparse, json, sys
from decimal import Decimal as D, InvalidOperation

BOOKS = ("H", "B", "M", "E")
PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")
REASONS = {"growth": "рост", "turn": "оборот", "dd": "просадка"}


def fmt(x, n=2):
    return f"{D(x):,.{n}f}".replace(",", " ").replace(".", ",")


def select(data, window, pair):
    c = data["cases"][window]
    return dict(
        window=window,
        pair=pair,
        fee_bp_per_side=3,
        slip_bp=0,
        mode="US_DEVELOPMENT_WEIGHTS",
        **{k: c[k] for k in ("start", "end", "months", "ready", "cash", "open_usd")},
        books={
            k: {i: v for i, v in b.items() if i != "points"}
            for k, b in c["books"].items()
        },
        comparison=c["pairs"][pair],
        annual_adaptive_risk="UNKNOWN",
        independent_validation="UNKNOWN",
    )


def describe(v):
    x = v["comparison"]
    lines = [
        f"США   {v['start']} - {v['end']}   {v['months']} мес.   {v['window']}",
        f"Из них {v['ready']} мес. с выбором акций, {v['cash']} мес. по правилу денег",
        f"Старт {fmt(v['open_usd'], 0)} USD на счет, доли, комиссия 0,03% на сторону, без проскальзывания",
        (
            "Условно до 2021 года, включая все 270 месяцев STRICT. Для пропусков открытых позиций цена неизменна"
            if v["window"] == "FLAT"
            else "До первой подстановки цены в открытой позиции"
        ),
        "",
        "    Итог, USD   Рост/год   Оборот/год   Просадка   Сборы, USD",
    ]
    for k in BOOKS:
        b = v["books"][k]
        lines.append(
            f"{k} {fmt(b['nav_usd']):>11} {fmt(b['cagr_pct']):>9}% {fmt(b['turn_pct']):>11}% {fmt(b['dd_pct']):>9}% {fmt(b['fees_usd']):>12}"
        )
    lines += [
        "H - исторический Келли, B - Келли с бустингом, M - Марковиц R131, E - равные веса",
        "",
        f"{v['pair']}   {fmt(x['delta_usd'])} USD   рост отношения капиталов за год {fmt(x['year_pct'], 4)}%",
        f"Разности в п.п.   Оборот за год {fmt(x['turn_pp'])}   Максимальная просадка по месяцам {fmt(x['dd_pp'])}",
        "Пороги   Рост от 0,5%   Оборот до +25 п.п.   Просадка до +5 п.п.",
        "Условия не выполнены - " + ", ".join(REASONS[k] for k in x["failed_criteria"])
        if x["failed_criteria"]
        else "Три условия выполнены, остальные критерии S01 требуют отдельной оценки",
    ]
    m = x["components"]
    lines += [
        "Вклад в USD по общему масштабу пары"
        + (" через H" if len(x["route"]) > 1 else ""),
        f"Состав {fmt(m['selection_usd'])}   Доля акций {fmt(m['equity_usd'])}   Комиссии {fmt(m['fee_usd'])}",
    ]
    r = x["statistics"]
    if r["direct_status"] == "OK":
        lines.append(
            f"95%-й интервал среднего логарифма отношения за месяц, блок 6 мес. [{fmt(r['low'], 4)}; {fmt(r['high'], 4)}] б.п. (округлено)"
        )
    else:
        lines.append(
            "Прямой 95%-й интервал UNKNOWN. Для суммы двух рядов есть только граница числа повторов"
        )
    lines += [
        "Данные разработки. Годовой риск адаптивных правил и независимое подтверждение UNKNOWN"
    ]
    return "\n".join(lines)


def main(args=None):
    p = argparse.ArgumentParser(description=__doc__, prog="vkr.py us")
    p.add_argument(
        "--pair", choices=PAIRS, default="B-M", help="левый счет относительно правого"
    )
    p.add_argument(
        "--flat", action="store_true", help="условное продолжение еще на 30 месяцев"
    )
    p.add_argument("--json", action="store_true", help="получить данные сравнения")
    a = p.parse_args(args)
    try:
        v = select(
            json.loads((Path(__file__).parent / "output/data.json").read_bytes()),
            "FLAT" if a.flat else "STRICT",
            a.pair,
        )
        print(json.dumps(v, ensure_ascii=False, indent=2) if a.json else describe(v))
    except (OSError, ValueError, TypeError, KeyError, InvalidOperation):
        print("STOP - проверьте файлы R215", file=sys.stderr)
        return 2
    return 0
