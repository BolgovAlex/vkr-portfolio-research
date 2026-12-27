"""Фрагмент рукописи по моментам фиксированной корзины"""

from decimal import Decimal, localcontext
from fractions import Fraction as F


def number(value, places=2):
    with localcontext() as context:
        context.prec = 65
        x = F(value)
        rendered = f"{Decimal(x.numerator) / Decimal(x.denominator):,.{places}f}"
    return rendered.replace(",", " ").replace(".", ",")


def display_interval(interval, places=2):
    low, high = map(F, interval)
    lo, hi = number(low, places), number(high, places)
    return lo if lo == hi else f"[{lo} … {hi}]"


def section(summary):
    rows = []
    for stats in summary["statistics"]:
        full = stats["full"]
        counts = stats["covariance_dependence"]
        year = "Все три старта" if stats["year"] == "all" else stats["year"]
        weak = full["B_WEAK"] + full["H_WEAK"]
        rows.append(f"| {year} | {stats['mode']} | {full['B_STRICT']} | {full['H_STRICT']} "
                    f"| {full['TRADEOFF_HIGHER_MEAN']} / {full['TRADEOFF_LOWER_MEAN']} "
                    f"| {full['EQUAL']} / {weak} / {full['UNKNOWN']} | {counts['OPPOSITE']} / {counts['EQUALITY_CHANGE']} |")
    table = "\n".join(rows)
    agreement = summary["arithmetic_agreement"]
    covariance_rows = []
    for item in summary["covariance_dependent"]:
        covariance_rows.append(f"| {item['signal']} | {item['mode']} | {number(item['delta_diagonal_bp2'])} "
                               f"| {number(item['delta_off_bp2'])} | {number(item['delta_var_bp2'])} |")
    flips = "\n".join(covariance_rows)

    max_rows = []
    for mode, result in summary["largest_volatility_change"].items():
        if result["status"] == "OK":
            for row in result["comparisons"]:
                max_rows.append(f"| {mode} | {row['signal']} | {display_interval(row['volatility_history_bounds_bp'], 6)} "
                                f"| {display_interval(row['volatility_boosted_bounds_bp'], 6)} "
                                f"| {display_interval(row['delta_volatility_bounds_bp'], 6)} |")
        else:
            max_rows.append(f"| {mode} | UNKNOWN | | | |")
    maximums = "\n".join(max_rows)
    maximum = summary["largest_volatility_change"]["once"]
    focus = maximum["comparisons"][0] if maximum["status"] == "OK" else None
    detail = detail_at_maximum(focus) if focus is not None else "Порядок наибольших изменений для once остается UNKNOWN"
    changed_dates = len({(row["year"], row["signal"]) for row in summary["covariance_dependent"]})
    return f"""# Среднее и дисперсия прогноза при неизменной корзине

Что меняется при замене исторического прогноза H на бустинг B, если доли остаются прежними? Для трех стартов разработки США сопоставлены {summary['signals']} сигналов 2019-2021 по календарю выдачи. Каждый из 16 выпусков имеет вес 1/20, остаток 1/5 условно находится в деньгах. M использует тот же исторический вход H. Для каждой арифметики отдельно взяты 60 сценариев с равными весами

## Расчет и проверка

Для выпуска i средняя простая доходность μᵢ = Σₖ rₖᵢ/60. Ковариация Cᵢⱼ = Σₖ(rₖᵢ − μᵢ)(rₖⱼ − μⱼ)/60. Сценарная доходность корзины Rₖ = Σᵢ rₖᵢ/20, множитель Gₖ = 1 + Rₖ. Среднее измерено в б.п. за один модельный период, дисперсия - в квадрате б.п.

Дисперсия корзины равна Σᵢ Cᵢᵢ/400 + 2 × Σ(i < j) Cᵢⱼ/400. Для B−H вычитаем одноименные слагаемые. При занулении внедиагональных элементов сохраняются маргинальные дисперсии выпусков и среднее корзины. Это проверка чувствительности к попарным связям при том же составе

Точные рациональные результаты получены из исходных значений binary64. Для всех {summary['prepared_matrices']} матриц проверен SHA-256 по 960 значениям в выданном порядке. Дисперсия, полученная из ковариаций, точно совпала с прямой дисперсией 60 сценарных доходностей корзины. Результат каждого сигнала воспроизвелся на отдельном срезе. На {summary['isolation']['future_removal']} сигналах с более поздними записями проверены их удаление и подмена после разбора

## Где вывод зависит от ковариаций

Строгое доминирование требует одновременно более высокого среднего и меньшей дисперсии. В компромиссах направление задано по B−H. Слабое доминирование учитывает равенство одного показателя, совпадение - обоих

| Старт | Арифметика | B строго | H строго | Компромисс при росте / снижении среднего B | Совпадение / слабое / UNKNOWN | Смена знака риска / переход через равенство |
|---|---|---:|---:|---:|---:|---:|
{table}

Направления изменений среднего, полной и диагональной дисперсии совпали у once и separate на {agreement['same_sign_dates']} из {agreement['comparable_dates']} сопоставимых дат. Число сигналов, на которых учет ковариаций меняет знак или равенство, равно {changed_dates}. Ниже показана разность B−H, определенная по точным дисперсиям

| Сигнал | Арифметика | Δ собственных, б.п.² | Δ парных, б.п.² | Δ полной дисперсии, б.п.² |
|---|---|---:|---:|---:|
{flips}

В наблюдаемом случае диагональная часть у B растет, а изменение парных слагаемых снижает общую дисперсию настолько, что итоговый риск по прогнозу B оказывается ниже. Волатильность дает тот же порядок, что и дисперсия

## Наибольшее изменение волатильности

| Арифметика | Сигнал | H, б.п. | B, б.п. | B−H, б.п. |
|---|---|---:|---:|---:|
{maximums}

{detail}

Сравнение относится к выданным сценариям одного модельного периода на фиксированных долях. Даты описывают три старта разработки. Фактический результат, прогнозная точность и годовой риск остаются UNKNOWN. Вклад замены выпуска на 31.08.2021 отдельно не идентифицирован
"""


def detail_at_maximum(focus):
    strong = []
    for key, label in (("history_bp2", "H"), ("boosted_bp2", "B"), ("change_bp2", "B−H")):
        for pair in focus["leading_pairs"][key]:
            strong.append(f"| {label} | {pair['first']} | {pair['second']} | {number(pair['contribution_bp2'])} |")
    pair_table = "\n".join(strong)
    fraction = 100 * focus["delta_off_bp2"] / focus["delta_var_bp2"] if focus["delta_var_bp2"] else None
    portion = f" ({number(fraction)}% изменения)" if fraction is not None else ""
    return f"""На {focus['signal']} изменение среднего B−H составляет {number(focus['delta_mean_bp'])} б.п., дисперсии {number(focus['delta_var_bp2'])} б.п.². Собственные слагаемые дают {number(focus['delta_diagonal_bp2'])} б.п.², парные дают {number(focus['delta_off_bp2'])} б.п.²{portion}. Внедиагональные ковариации учитывают и степень связи, и масштабы разброса выпусков

| Наибольшее по модулю парное слагаемое | Выпуск 1 | Выпуск 2 | Вклад, б.п.² |
|---|---|---|---:|
{pair_table}

Для всех дат и обеих арифметик сохранены пары с наибольшим вкладом по модулю. [Таблица пар](pair_leaders.csv)"""
