"""При заданной ставке показывает обе стороны сравнения и границы результата"""

import argparse, json
from pathlib import Path
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING

RATES = (0, 3, 5, 10, 25, 50)
GROWTH = dict(
    ABOVE="выше порога 0,5% в год",
    BELOW="положительный, ниже 0,5% в год",
    NEGATIVE="отрицательный",
    NONPOSITIVE="неположительный",
    AT_LEAST="не ниже порога 0,5% в год",
    UNKNOWN="знак или порог не установлен",
)
LIMIT = dict(PASS="соблюден", FAIL="превышен", UNKNOWN="не установлен")


def span(row, key, n=2):
    vals = []
    for suffix, how in (("low", ROUND_FLOOR), ("high", ROUND_CEILING)):
        v = D(row[key + "_" + suffix]).quantize(D(1).scaleb(-n), rounding=how)
        vals.append(f"{v:,f}".replace(",", " ").replace(".", ","))
    return vals[0] if vals[0] == vals[1] else "от " + vals[0] + " до " + vals[1]


def select(rows, pair, rate, flat):
    period = "FLAT" if flat else "STRICT"
    found = [
        r for r in rows if (r["period"], r["pair"], r["fee_bp"]) == (period, pair, rate)
    ]
    if len(found) != 1:
        raise ValueError("пара и комиссия")
    return found[0]


def describe(rows, pair, rate, flat):
    r = select(rows, pair, rate, flat)
    first, second = pair.split("-")
    return "\n".join(
        (
            f"США   {pair}   {r['period']}   31.12.1996 - {'.'.join(r['end'].split('-')[::-1])}   {r['months']} мес.",
            "H - Келли, B - Келли с бустингом, M - Марковиц R131, E - равные веса",
            f"Старт по 100 000 USD, комиссия {rate} б.п. на сторону, доли после затрат фиксированы",
            "Пропуски открытых позиций заменены нулевым изменением"
            if flat
            else "До первой подстановки по открытой позиции",
            f"Капитал {first}   {span(r, 'left_usd')} USD",
            f"Капитал {second}   {span(r, 'right_usd')} USD",
            f"Разность   {span(r, 'difference_usd')} USD до ликвидации",
            f"Средний логарифм отношения роста   {span(r, 'mean_bp', 4)} б.п. в месяц",
            f"Относительный эффект за год   {span(r, 'year_pct', 4)}%   {GROWTH[r['growth']]}",
            f"Разность годовых оборотов   {span(r, 'turnover_pp')} п.п.   предел 25 п.п. {LIMIT[r['turnover']]}",
            f"Разность максимальных просадок по месяцам   {span(r, 'drawdown_pp')} п.п.   предел 5 п.п. {LIMIT[r['drawdown']]}",
            f"Статистический вывод   {r['statistical']}   Годовой VaR адаптивной политики   {r['adaptive_var']}",
            "Диапазоны отражают точность оценки на прежних долях без повторной оптимизации",
        )
    )


def main(args):
    p = argparse.ArgumentParser(prog="vkr.py fees", description=__doc__)
    p.add_argument("pair", choices=("H-M", "B-H", "H-E"))
    p.add_argument(
        "--bp", choices=RATES, type=int, default=10, help="комиссия в б.п. на сторону"
    )
    p.add_argument(
        "--flat", action="store_true", help="условное продолжение до конца 2021 года"
    )
    p.add_argument("--json", action="store_true", help="числа для выбранной строки")
    a = p.parse_args(args)
    try:
        rows = json.loads((Path(__file__).parent / "output/data.json").read_bytes())[
            "rows"
        ]
        print(
            json.dumps(select(rows, a.pair, a.bp, a.flat), ensure_ascii=False)
            if a.json
            else describe(rows, a.pair, a.bp, a.flat)
        )
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError):
        p.error("STOP - проверьте сводку R212")
    return 0
