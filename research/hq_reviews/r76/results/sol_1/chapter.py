"""Фрагмент рукописи по результатам измерений R76"""

from decimal import Decimal, localcontext
from fractions import Fraction


def number(value, places=2):
    value = Fraction(value)
    with localcontext() as context:
        context.prec = 50
        rendered = f"{Decimal(value.numerator) / Decimal(value.denominator):,.{places}f}"
        return rendered.replace(",", " ").replace(".", ",")


def usd(micro):
    return number(Fraction(micro) / 1_000_000)


def percent(ratio):
    return number(100 * Fraction(ratio), 4)


def section(evidence, bounds):
    books = evidence["books"]
    h, b, m = (books[key] for key in ("H", "B", "M"))
    comparison = evidence["denominator_comparison"]
    h_run = evidence["runs"]["H"][0]
    signal_date = h["by_signal"][1]["signal"]
    turnover_rows, frequency_rows, bound_rows = [], [], []
    for model, result in books.items():
        turnover_rows.append(
            f"| {model} | {usd(result['buy_micro'])} | {usd(result['sell_micro'])} | {usd(result['gross_micro'])} "
            f"| {result['gross_bp']} | {result['half_gross_bp']} | {result['signal_gross_bp']} "
            f"| {usd(result['net_abs_micro'])} | {usd(result['replacement_micro'])} |"
        )
        signals = result["signal_closes"]
        frequency = percent(Fraction(result["any_days"], result["observations"]))
        frequency_rows.append(
            f"| {model} | {result['equity_days']} | {result['issue_days']} | {result['joint_days']} "
            f"| {result['any_days']} ({frequency}%) | {result['longest_any']} "
            f"| {signals['equity_days']} / {signals['issue_days']} / {signals['joint_days']} / {signals['any_days']} |"
        )
    for point in bounds["closing_bounds"]:
        cap_status = ("да" if point["equity_breach"] else "нет", "да" if point["issue_breach"] else "нет")
        bound_rows.append(
            f"| {point['date']} | {usd(point['nav_micro'])} | {usd(point['equity_micro'])} | {usd(point['largest_micro'])} "
            f"| {percent(point['equity_fraction'])} | {percent(point['largest_fraction'])} "
            f"| {cap_status[0]} / {cap_status[1]} | {point['min_issues_above_10pct']}-{point['max_issues_above_10pct']} |"
        )

    turnover_table = "\n".join(turnover_rows)
    frequency_table = "\n".join(frequency_rows)
    bound_table = "\n".join(bound_rows)
    witness_min, witness_max = bounds["same_totals"]
    closing = bounds["closing_bounds"][-1]
    low, high = (sum(10 * value > closing["nav_micro"] for value in example["values_micro"].values())
                 for example in (witness_min, witness_max))
    return f"""# Оборот, смена состава и концентрация по закрытиям

Может ли книга с большим валовым оборотом оборачиваться медленнее относительно собственного капитала? И достаточно ли среза на сигналах, чтобы судить о концентрации между ними? Ниже три независимых вымышленных ряда с начальным капиталом 100 000 USD и {h['observations']} закрытиями на общей шкале М04

## Выбор знаменателя оборота

Для исполнений окна j обозначим покупки Bⱼ и продажи Sⱼ в USD без комиссии. Валовой оборот G = Σ(Bⱼ + Sⱼ). Валовой оборот от старта равен 10 000 × G/V₀ б.п., полуоборот по этой конвенции равен его половине. При динамической базе складываются 10 000 × (Bⱼ + Sⱼ)/Vⱼ, где Vⱼ - NAV на закрытии сигнала перед исполнением. Для первого окна это стартовый капитал

| Книга | Покупки, USD | Продажи, USD | Валовой, USD | Валовой от старта, б.п. | Полуоборот, б.п. | Сумма от NAV сигналов, б.п. | Абсолютный нетто-объем, USD | Двусторонняя замена, USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
{turnover_table}

При одинаковом старте и положительных оборотах положим V̂ = G / Σ((Bⱼ + Sⱼ)/Vⱼ). Это среднее гармоническое предсигнальных NAV с весами по исполненному обороту. Если Gₓ > Gᵧ, порядок меняется ровно при 1 < Gₓ/Gᵧ < V̂ₓ/V̂ᵧ. Равенство правой границе дает ничью на динамической базе. В примере H выше M на {int(h['gross_bp']) - int(m['gross_bp'])} б.п. от старта и ниже на {int(m['signal_gross_bp']) - int(h['signal_gross_bp'])} б.п. относительно NAV сигналов. Отношение оборотов равно {comparison['gross_ratio']}, а отношение эффективных знаменателей равно {number(comparison['effective_nav_ratio'], 6)}

Внутри окна Bⱼ + Sⱼ = |Bⱼ − Sⱼ| + 2 min(Bⱼ, Sⱼ). Первый член измеряет абсолютный объем увеличения или уменьшения вложения по ценам сделок, второй - встречную замену в денежном выражении. У H во втором окне {usd(h['by_signal'][1]['gross_micro'])} USD состоят из {usd(h['by_signal'][1]['net_abs_micro'])} USD чистого сокращения и {usd(h['by_signal'][1]['replacement_micro'])} USD двусторонней замены. Сумма абсолютных изменений по окнам равна {usd(h['net_abs_micro'])} USD, тогда как абсолютная разность годовых покупок и продаж составляет {usd(abs(h['buy_micro'] - h['sell_micro']))} USD. Денежная замена совместима с разными наборами выпусков

## Частота и продолжительность превышений

На каждом закрытии доля акций равна E/V, доля крупнейшей позиции L/V. Считаем строгие превышения 80% и 10%, их пересечение и объединение. Серия идет по соседним торговым закрытиям. Дополнительный срез берет {h['signal_closes']['observations']} дат сигналов, включая старт без позиций

| Книга | Дней выше 80% | Дней выше 10% | Дней с обоими | Дней хотя бы с одним (частота) | Максимальная серия, дней | На сигналах 80% / 10% / оба / хотя бы одно |
|---|---:|---:|---:|---:|---:|---:|
{frequency_table}

При одинаковых покупках и продажах H и B имеют одинаковое пересечение и частоту. У H все {h_run['days']} дней идут подряд с {h_run['first']} по {h_run['last']}. У B максимальная серия составляет {b['longest_any']} закрытие. На сигнальном закрытии {signal_date} у H превышены оба потолка, а на всех датах сигналов B превышений нет. Нулевой результат сигнальной выборки совместим с превышениями в промежутках. У M превышений нет на всей шкале. При точном равенстве на {bounds['closing_bounds'][1]['date']} обе доли считаются допустимыми

## Границы выводов по укрупненным суммам

| Дата в H | NAV, USD | Акции, USD | Крупнейшая, USD | Акции, % | Крупнейшая, % | Выше 80% / выше 10% | Возможное число выпусков выше 10% |
|---|---:|---:|---:|---:|---:|---|---:|
{bound_table}

Тройки V, E, L достаточно для обоих ответов о долях на закрытии. Если 10L ≤ V, превышений отдельного лимита нет. Если 10L > V, крупнейшая позиция уже дает одно превышение. При положительном целочисленном пороге floor(V/10) в micro остальную стоимость можно разбить на позиции в пределах лимита. Верхняя граница равна 1 + floor((E − L) / (floor(V/10) + 1)). Она достигается, если после крупнейшей позиции заполнить остальные минимальными суммами строгого превышения и выделить остаток в еще одну позицию при его ненулевой величине. При пороге 0 micro каждое положительное вложение превышает лимит, поэтому минимум равен ceil(E/L)

Два набора из {len(witness_min['values_micro'])} вымышленных позиций дают одинаковые V, E и L на {closing['date']}. В одном {low} выпуск выше 10%, в другом {high}. Для числа и состава конкретных нарушений нужны стоимости по выпускам. Для вывода о работе решателя нужны его предсигнальный вход, целевые доли и отдельно исполненные количества с отметками после сделки. Изменение доли между закрытиями также зависит от переоценки и изменения общего NAV

Выводы относятся к описанию вымышленных закрытий и факта пересечения порогов. Проверка целевых ограничений и годового риска требует соответствующих данных опыта. Допуск М04 остается NOT_GRANTED, годовой рыночный исход UNKNOWN
"""
