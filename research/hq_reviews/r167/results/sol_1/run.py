"""Расчет счетчиков R167 и текст с публичными результатами"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import DETAIL, FIRST_PASS, OK_FIELDS, _summaries, feed


def verify_savings(rows):
    """Проверить, что касса NET получает экономию только после текущего сигнала"""
    saved = dict.fromkeys(feed.PAIRS, feed.ZERO)
    for row in rows:
        for pair in feed.PAIRS:
            p = row["pairs"][pair]
            feed.require(p["K"] == saved[pair] and p["saving"] == 2 * feed.F * p["X"],
                         "Перенос экономии комиссии")
            saved[pair] += p["saving"]


def chapter(result, diagnostics):
    primary = result["HB"]["grid"]["0"]
    gap = diagnostics["HB"]["0"]
    table = [
        "| Пара | Зачет, % | SEPARATE | POOL | LOCK | NET | Впервые в POOL | Впервые в LOCK | Впервые в NET | Отказ в NET |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    separation = [
        "| Пара | Зачет, % | Нехватка только у первой | Только у второй | У обеих | У одной, и POOL отказан | Из обеих нехваток впервые проходит LOCK | Впервые проходит NET при X = 0 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    crossed = [
        "| Пара | Все переходы | Месяцы с X > EPS | Из них готовые сигналы |",
        "|---|---:|---:|---:|",
    ]
    for pair, totals in result.items():
        crossed.append(f"| {pair} | {totals['n']} | {totals['crossed']} | {totals['active_crossed']} |")
        for pct, grid in totals["grid"].items():
            values = (grid[key] for key in (*OK_FIELDS, *FIRST_PASS[1:]))
            table.append(f"| {pair} | {pct} | " + " | ".join(map(str, values)) + " |")
            detail = diagnostics[pair][pct]
            separation.append(f"| {pair} | {pct} | " + " | ".join(str(detail[key]) for key in DETAIL) + " |")
    table = "\n".join(table)
    separation = "\n".join(separation)
    crossed = "\n".join(crossed)
    main_test = "подтверждена" if primary["net_ok"] > primary["pool_ok"] else "не подтверждена"

    return f"""# R167 Sol 1. От общей кассы к сокращению встречных сделок

При равных стартовых долях и нулевом немедленном зачете число первых допусков у пары HB составляет **{primary['pool_only']} в POOL, {primary['current_only']} в LOCK и {primary['past_only']} в NET**. Число отказов в NET - {primary['failed']} из {result['HB']['n']}. Гипотеза о дополнительном допуске после объединения кассы {main_test}

При раздельной оплате HB и нулевом зачете число месяцев с нехваткой у обеих книг - {gap['both_short']}, с нехваткой только у одной - {gap['only_first_short'] + gap['only_second_short']}. Число первых допусков в LOCK при нехватке у обеих - {gap['current_both_short']}. В NET накопленная экономия на комиссии покрывает дефицит, оставшийся после LOCK. Число первых допусков NET без встречных заявок на текущем сигнале - {gap['past_without_cross']}

## Порядок допуска

Пусть gₐ и gᵦ - потребности каждой исходной книги в долларах, каждая равна (1+f)P−C−ρ(1−f)S. SEPARATE проходит, если обе потребности не больше EPS. При равном стартовом распределении потребность POOL равна (gₐ+gᵦ)/2. Суммарная касса может покрыть нехватку одной книги за счет свободных денег другой. При gₐ > EPS и gᵦ > EPS среднее также выше EPS, поэтому объединение кассы само по себе обе нехватки устранить не может

По сопоставимым выпускам исключение встречных поручений уменьшает покупку и продажу на одинаковый X. Выходы без сопоставленного выпуска сохраняются в продажах. При переходе от POOL к LOCK потребность уменьшается на [1+f−ρ(1−f)]X. При нулевом зачете уменьшается вся оплата исключенной покупки с комиссией, при полном зачете остается выигрыш 2fX. Переход к NET дополнительно уменьшает потребность на K, экономию прошлых сигналов. Текущая экономия уже вошла в оплату текущих поручений и попадает в K только со следующего сигнала

SEPARATE, POOL, LOCK и NET образуют вложенные множества допустимых месяцев. Сравнение точное, при нехватке ровно 0,00001 USD допуск сохраняется. Пять непересекающихся исходов - оплата уже в SEPARATE, первый допуск в POOL, LOCK или NET, либо отказ даже в NET. Столбцы с названиями режимов показывают накопленное число допусков

{table}

## Где не хватало одной кассы и где обеих

В первых трех числовых столбцах показаны взаимоисключающие случаи отказа отдельных книг. Если нехватка только у одной, POOL может как пройти, так и остаться с дефицитом. Последние два столбца показывают частные случаи механизма допуска

{separation}

Порог X > EPS применяется только к счетчику встречных заявок. Суммы любого положительного размера участвуют в точном денежном балансе. Готовые сигналы показаны внутри этого же счетчика

{crossed}

## Искусственный пример

Пусть каждый из двух вымышленных исходных счетов имеет кассу 2 USD. В одной книге нужно продать бумагу A на 9 USD и купить B на 9 USD, в другой - продать B и купить A на ту же сумму. При нулевом зачете и комиссии 0,03% на сторону обе книги требуют 9,0027 USD для покупок. При равном стартовом масштабировании общая касса равна 2 USD, а оплата покупок POOL остается 9,0027 USD. После сокращения встречных заявок LOCK сохраняет итоговые позиции и обходится без этих внешних покупок. Для допуска в этом примере достаточно текущего сокращения оборота

## Воспроизведение и область вывода

Из корня частичной копии запустить авторские тесты и расчет в новый каталог вне репозитория

~~~sh
r=research/hq_reviews/r167/results/sol_1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R167_DATA"
~~~

Расчет использует один вызов feed.panel и выводит эту записку со счетчиками. В summary.json сохраняется только словарь сборки. После первой нехватки следующие пробы и накопленная экономия условны на полном выполнении предыдущих архивных поручений. Они описывают потребность на сохраненных состояниях за 270 переходов разработки США. Фактическое исполнение, цены и сроки зачисления остаются UNKNOWN
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    out = args.out.resolve()
    if root != HERE.parents[4] or out.is_relative_to(root) or out.exists():
        raise SystemExit("STOP - укажите корень копии и новый каталог выхода вне копии")
    try:
        rows = feed.panel(args.data)
        verify_savings(rows)
        result, diagnostics = _summaries(rows, detail=True)
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - нарушен контракт входа или разбиения допуска") from None

    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps({"result": result}, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(chapter(result, diagnostics), end="")


if __name__ == "__main__":
    main()
