"""Открытая сводка Sol 1 по обычным расчетам в SYM"""

import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from api import _study, feed


def labels(flags):
    return ", ".join(str(u) for u, passed in zip(feed.GRID, flags, strict=True) if passed) or "нет"


def sequence(values):
    return " / ".join(values)


def section(summary):
    result, diagnostics = summary["result"], summary["diagnostics"]
    half = feed.GRID.index(50)
    paid = result["10"]["HM"]["0"]["sym"][half]
    answer = "достаточно" if paid else "недостаточно для гарантии"
    base_half = "да" if diagnostics["10"]["HM"]["0"]["base"]["funded"][half] else "нет"
    low_half = "да" if diagnostics["10"]["HM"]["0"]["low"]["funded"][half] else "нет"
    table = [
        "| Комиссия, б.п. | Зачет, % | Допустимые u, % | 0,5% в год | 0,10% в год |",
        "|---:|---:|---|---|---|",
    ]
    paths = [
        "| Комиссия, б.п. | Зачет, % | Исходный путь - оплаченные u, % | Минимум R162 - оплаченные u, % | 0,10% исходный | 0,10% минимум R162 |",
        "|---:|---:|---|---|---|---|",
    ]
    for fee in result:
        for rho, values in result[fee]["HM"].items():
            extra = diagnostics[fee]["HM"][rho]
            table.append(f"| {fee} | {rho} | {labels(values['sym'])} | "
                         f"{sequence(values['hurdle'])} | {sequence(extra['small_hurdle'])} |")
            base, low = extra["base"], extra["low"]
            paths.append(f"| {fee} | {rho} | {labels(base['funded'])} | {labels(low['funded'])} | "
                         f"{sequence(base['small_hurdle'])} | {sequence(low['small_hurdle'])} |")
    table = "\n".join(table)
    paths = "\n".join(paths)
    financed_statuses = [
        status for by_book in result.values() for case in by_book["HM"].values()
        for paid, status in zip(case["sym"], case["hurdle"], strict=True) if paid
    ]
    main_hurdle = ""
    if financed_statuses and all(status == "BELOW" for status in financed_statuses):
        main_hurdle = "На всех точках сетки с гарантией оплаты даже верхняя граница ниже 0,5% в год"
    small_pass = [
        f"{fee} б.п., зачет {rho}%, размещение {u}%"
        for fee, by_book in diagnostics.items() for rho, case in by_book["HM"].items()
        for u, status in zip(feed.GRID, case["small_hurdle"], strict=True)
        if status == "AT_LEAST"
    ]
    small_hurdle = (
        "Гарантия не менее 0,10% в год есть на точках сетки - " + " и ".join(small_pass)
        if small_pass else "Гарантия 0,10% в год остается вне подтвержденных точек сетки"
    )
    threshold_notes = ". ".join(note for note in (main_hurdle, small_hurdle) if note)
    witness = diagnostics["10"]["HM"]["75"]
    three_quarters = feed.GRID.index(75)
    witness_note = ""
    if (witness["base"]["small_hurdle"][three_quarters] == "AT_LEAST"
            and witness["low"]["small_hurdle"][three_quarters] == "BELOW"):
        witness_note = (
            "При комиссии 10 б.п., зачете 75% и размещении 75% исходный путь достигает 0,10% в год. "
            "Оплаченный путь минимума R162 остается ниже порога, поэтому общей гарантии здесь нет"
        )
    return f"""# Что меняет выделение денег для оплаты H и M

При комиссии 10 б.п. на сторону и нулевом немедленном зачете продаж **половины капитала в деньгах {answer}** оплаты обеих книг на всех общих календарях SYM. При размещении 50% совместная оплата на исходных ценах - {base_half}, на календаре минимума H/M из R162 - {low_half}

## Когда денег хватает в обычный срок

У каждого владельца своя доля размещения u и отдельно доступные 1−u. Пусть V - капитал прежнего счета перед покупкой в единицах его собственного начального капитала, Q - оплата покупок, C - входящие деньги, L - чистая выручка. Платежи Q, C и L выражены в долях V. При немедленном зачете доли ρ потребность равна d = Q − C − ρL. Покупки можно оплатить тогда и только тогда, когда uV max(d, 0) ≤ 1−u. В коде допуск платежа составляет 10⁻¹⁰ исходного капитала. Из денежного баланса C + L − Q = A(1−W) ≥ 0 следует d ≤ (1−ρ)L. Выручка, поступающая после покупки, покрывает временное использование денег. При обычном сроке эти деньги снова доступны до следующего пакета

В SYM сдвиг увеличивает обе ставки потерь на покупках и продажах. Для фиксированного масштаба A это повышает левую часть уравнения A + κ_b P(A) + κ_s S(A) = 1. Она строго возрастает по A, поскольку продажи убывают со скоростью не более суммарного веса акций W, а κ_s W < 1. Значит, дорогое исполнение уменьшает или сохраняет A. Следующие нормированные веса при тех же целях и исходах остаются прежними. Прошлые дорогие месяцы могут только уменьшить V, поэтому максимум потребности достигается при исходных ценах до проверяемого пакета. Для текущей даты достижимы обе разрешенные цены, одной дорогой даты достаточно. Если D_cash - максимум V max(d, 0) по обеим книгам, датам и разрешенным ценам, общая доля проходит условие u ≤ 1/(1 + D_cash). Каждый владелец обеспечивает свой платеж собственными деньгами

## Граница относительного роста

При оплате всего пути конечный капитал владельца равен 1−u+uV после восстановления временно использованных денег. Для единого календаря пусть D = ln(V_H/V_M), а w = uV_M/(1−u+uV_M). Тогда логарифм отношения капиталов владельцев равен ln(1 + w(exp(D)−1)). При u > 0 его знак совпадает со знаком D, а при 0 < u < 1 модуль меньше модуля ненулевого D. Для фиксированного календаря эффект по модулю возрастает с u. При u = 0 два владельца сохраняют одинаковые деньги

Формула возрастает по D, а по w возрастает при D > 0 и убывает при D < 0. Для каждого края исходного D поэтому берем соответствующий край V_M с учетом знака. Границы V_M находятся отдельно. Нижний край достигается на не более чем 27 наибольших потерях логарифма своей книги, верхний - при исходных ценах. Получаем внешнюю границу для всех общих календарей. Края D и V_M могут соответствовать разным календарям

В искусственном примере первый календарь дает конечные множители H = 2,2 и M = 2, а второй дает H = 0,56 и M = 0,5. При полном размещении отношение меньше на первом календаре, 1,10 против 1,12. При размещении половины отношение меньше на втором, 1,04 против примерно 1,067. Поэтому календарь минимума исходного H/M остается конкретной проверкой оплаты и роста. Для нового отношения его экстремальность потребовала бы отдельного доказательства

## Статусы на сетке

Все статусы роста в каждой ячейке идут по u = 0 / 25 / 50 / 75 / 100%. BELOW означает, что даже верхний край ниже указанного порога. AT_LEAST означает, что нижний край достигает порога. UNRESOLVED означает, что внешняя граница не решает вопрос. STOP означает отсутствие гарантии оплаты. Сравнение сделано по накопленным логарифмам со шкалой 270/12, без округления порогов

{table}

{threshold_notes}

Для исходного пути и общего календаря минимума H/M из R162 проверка прекращается до первого необеспеченного платежа. Для каждого полностью оплаченного пути его статус сравнен с внешними границами во всех режимах, где есть гарантия общего класса

{paths}

{witness_note}

## Область вывода

Проверка использует 270 переходов разработки США, сохраненные дробные цели, обычный срок расчетов и до 27 общих дорогих месяцев со сдвигом цены 0,10% на каждую сторону. SYM задает симметричный сдвиг. Для произвольной асимметрии BOX и дополнительной задержки нужны отдельные гарантии. Исторический максимум потребности служит условием ретроспективной проверки. Фактическое исполнение, целые лоты и независимый результат остаются UNKNOWN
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
        result, diagnostics = _study(rows, paths=True)
    except FileNotFoundError:
        raise SystemExit("UNKNOWN - отсутствует обязательный файл входа") from None
    except (ValueError, KeyError, TypeError, ArithmeticError, StopIteration):
        raise SystemExit("STOP - нарушен контракт входа, оплаты или границ") from None

    summary = {"result": result, "diagnostics": diagnostics}
    out.mkdir(parents=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
