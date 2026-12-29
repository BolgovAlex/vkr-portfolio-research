"""Таблицы, точные свидетели и текст для ВКР"""

from collections import Counter
from fractions import Fraction
from math import ceil

from bounds import (ISSUE_CAP, METHODS, MODES, NOTIONAL_USD, PRICE_SETS, TOTAL_CAP,
                    Case, Day, Witness, dollars, extreme_move, relative_bp)
from inputs import KEY_FIELDS, MANIFEST_HASH, REVISION


DAY_FIELDS = KEY_FIELDS[:3]
PAIRED_DATE = "2021-12-09"
METRIC_FIELDS = ("common", "independent", "common_without_candidate", "independent_without_candidate")


def decimal(value: Fraction | int | None, *, upper: bool = False) -> str:
    if value is None:
        return ""
    scaled = Fraction(value) * 1_000_000
    digits = ceil(scaled) if upper else round(scaled)
    whole, rest = divmod(abs(digits), 1_000_000)
    return f"{'-' if digits < 0 else ''}{whole}.{rest:06d}"


def ru(value: Fraction | int, *, upper: bool = False) -> str:
    return decimal(value, upper=upper).replace(".", ",")


def orientations(cases: list[Case]):
    for case in cases:
        for method in METHODS:
            price = case.prices.get(method)
            bp = relative_bp(price, case.previous) if price is not None else None
            yield (*case.key, method, decimal(case.previous), decimal(price),
                   decimal(price - case.previous if price is not None else None), decimal(bp),
                   decimal(dollars(ISSUE_CAP * bp) if bp is not None else None),
                   "OK" if price is not None else "UNKNOWN",
                   "" if price is not None else "ABSENT_IN_R86_PRIORITY", case.price_status)


def ranges(cases: list[Case]):
    for case in cases:
        full = extreme_move(case, True)
        reduced = extreme_move(case, False)
        yield (*case.key, decimal(full.from_cents), decimal(full.to_cents),
               decimal(reduced.from_cents), decimal(reduced.to_cents),
               full.before, full.after, reduced.before, reduced.after,
               decimal(ISSUE_CAP * full.issue_bp, upper=True), decimal(ISSUE_CAP * reduced.issue_bp, upper=True),
               case.ordinal, "OUTSIDE_SIGNAL_LIST" if case.ordinal is None else "ON_SIGNAL_LIST",
               case.price_status, "UNKNOWN")


def daily_bounds(days: list[Day]):
    for day in days:
        values = tuple(witness.bp for result in day.variants() for witness in (result.common, result.independent))
        yield (*day.key, *(decimal(value, upper=True) for value in values),
               *(decimal(dollars(value), upper=True) for value in values), *(str(value) for value in values),
               len(day.cases), "|".join(sorted({case.price_status for case in day.cases})),
               "|".join(day.full.common_methods), "|".join(day.without_candidate.common_methods))


def common_pairs(days: list[Day]):
    for day in days:
        for price_set, result in zip(PRICE_SETS, day.variants(), strict=True):
            for pair in result.pairs:
                yield (*day.key, price_set, pair.before, pair.after,
                       decimal(pair.forward.bp, upper=True), decimal(pair.reverse.bp, upper=True),
                       str(pair.forward.bp), str(pair.reverse.bp))


def witnesses(days: list[Day]):
    rows = []
    for day in days:
        for price_set, result in zip(PRICE_SETS, day.variants(), strict=True):
            for mode, witness in zip(MODES, (result.common, result.independent), strict=True):
                for term in witness.terms:
                    move = term.move
                    rows.append((*move.case.key, price_set, mode, move.before, move.after, decimal(move.case.previous),
                                 decimal(move.from_cents), decimal(move.to_cents), decimal(move.issue_bp),
                                 decimal(term.weight), decimal(term.contribution_bp), str(term.contribution_bp),
                                 decimal(dollars(term.contribution_bp))))
    return sorted(rows, key=lambda row: row[:6])


def csv_tables(cases: list[Case], days: list[Day]):
    return (
        ("orientations", (*KEY_FIELDS, "method", "previous_cents", "price_cents", "delta_cents", "relative_bp",
                          "delta_usd_at_10pct", "status", "reason", "r86_price_status"), orientations(cases)),
        ("ranges", (*KEY_FIELDS, "low_cents", "high_cents", "low_without_candidate", "high_without_candidate",
                    "low_method", "high_method", "low_method_without_candidate", "high_method_without_candidate",
                    "single_bp_at_10pct", "single_without_candidate_bp_at_10pct", "ordinal",
                    "ordinal_status", "r86_price_status", "independent_close_status"), ranges(cases)),
        ("bounds", (*DAY_FIELDS, *(f"{field}_bp" for field in METRIC_FIELDS),
                    *(f"{field}_usd" for field in METRIC_FIELDS), *(f"{field}_bp_exact" for field in METRIC_FIELDS),
                    "issues", "r86_price_status", "common_methods", "common_methods_without_candidate"),
         daily_bounds(days)),
        ("common_pairs", (*DAY_FIELDS, "price_set", "from_method", "to_method", "forward_bp", "reverse_bp",
                          "forward_bp_exact", "reverse_bp_exact"), common_pairs(days)),
        ("witnesses", (*KEY_FIELDS, "price_set", "mode", "from_method", "to_method", "previous_cents",
                       "from_cents", "to_cents", "signed_issue_bp", "weight", "contribution_bp",
                       "contribution_bp_exact", "contribution_usd"), witnesses(days)),
    )


def bound_value(witness: Witness) -> dict[str, str]:
    return dict(bp=decimal(witness.bp, upper=True), bp_exact=str(witness.bp),
                usd=decimal(dollars(witness.bp), upper=True))


def maxima(days: list[Day]) -> dict:
    metrics = {}
    for variant, price_set in enumerate(PRICE_SETS):
        for mode in MODES:
            candidates = [(day, getattr(day.variants()[variant], mode.lower())) for day in days]
            day, witness = max(candidates, key=lambda pair: pair[1].bp)
            metrics[f"{price_set}/{mode}"] = dict(date=day.key[2], signal=day.key[1], **bound_value(witness))
    return dict(days=len(days), cases=sum(len(day.cases) for day in days), maxima=metrics)


def case_groups(days: list[Day]) -> dict[str, list[Day]]:
    return {
        "ALL": days,
        "UNKNOWN": [day for day in days if all(case.price_status == "UNKNOWN" for case in day.cases)],
        "CASH_ONLY": [day for day in days if all(case.price_status == "CASH_ONLY" for case in day.cases)],
    }


def summary(cases: list[Case], days: list[Day], hashes: dict[str, str]) -> dict:
    paired = next(day for day in days if day.key[2] == PAIRED_DATE)
    paired_bounds = {f"{price_set}/{mode}": bound_value(witness)
                     for price_set, result in zip(PRICE_SETS, paired.variants(), strict=True)
                     for mode, witness in zip(MODES, (result.common, result.independent), strict=True)}
    return dict(status="OK", input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_HASH, inputs=hashes,
                market_use="STOP", independently_verified_close="UNKNOWN",
                previous_nav_example_usd=NOTIONAL_USD, issue_weight_cap=str(ISSUE_CAP), total_weight_cap=str(TOTAL_CAP),
                cases=len(cases), dates=len(days), price_status_counts=Counter(case.price_status for case in cases),
                out_of_signal_list=sum(case.ordinal is None for case in cases),
                unavailable_by_method={method: sum(method not in case.prices for case in cases) for method in METHODS},
                days_both_bounds_decrease_without_candidate=sum(
                    day.full.common.bp > day.without_candidate.common.bp
                    and day.full.independent.bp > day.without_candidate.independent.bp for day in days),
                cohorts={name: maxima(group) for name, group in case_groups(days).items()},
                paired_date=dict(date=PAIRED_DATE, security_ids=[case.key[3] for case in paired.cases],
                                 r86_price_status=[case.price_status for case in paired.cases], bounds=paired_bounds))


def section(days: list[Day], result: dict) -> str:
    paired = next(day for day in days if day.key[2] == PAIRED_DATE)
    price_rows = []
    report_methods = ("PREV", "CANDIDATE", "MEAN5", "MED5", "PEERS")
    for case in paired.cases:
        prices = " | ".join(ru(case.prices[method]) for method in report_methods)
        price_rows.append(f"| {case.key[3]} | {prices} |")
    price_table = "\n".join(price_rows)
    group_rows = []
    for group, name in (("ALL", "Все"), ("UNKNOWN", "UNKNOWN"), ("CASH_ONLY", "CASH_ONLY")):
        stats = result["cohorts"][group]
        cells = []
        for price_set in PRICE_SETS:
            for mode in MODES:
                row = stats["maxima"][f"{price_set}/{mode}"]
                cells.append(f'{row["bp"].replace(".", ",")} ({row["date"]})')
        group_rows.append(f'| {name} | {stats["cases"]} / {stats["days"]} | ' + " | ".join(cells) + " |")
    group_table = "\n".join(group_rows)
    examples = []
    for label, study in zip(("С кандидатом", "Без кандидата"), paired.variants(), strict=True):
        for mode, witness in (("Общий", study.common), ("Независимый", study.independent)):
            cells = []
            for term in witness.terms:
                move = term.move
                cells.append(f"{move.before} → {move.after}, {ru(term.weight * 100)}%, {ru(term.contribution_bp)}")
            examples.append(f"| {label} | {mode} | " + " | ".join(cells) +
                            f" | {ru(witness.bp, upper=True)} | {ru(dollars(witness.bp), upper=True)} |")
    example_table = "\n".join(examples)
    equal_at_cap = ISSUE_CAP * sum((term.move.issue_bp for term in paired.full.common.terms), start=Fraction(0))
    offset = ISSUE_CAP * paired.full.common.terms[1].move.issue_bp
    unknown_all = result["cohorts"]["UNKNOWN"]["maxima"]["ALL/INDEPENDENT"]
    unknown_excl = result["cohorts"]["UNKNOWN"]["maxima"]["WITHOUT_CANDIDATE/INDEPENDENT"]
    below_unknown = Fraction(unknown_all["bp_exact"]) - paired.full.common.bp
    above_unknown = paired.full.independent.bp - Fraction(unknown_all["bp_exact"])
    below_unknown_excl = Fraction(unknown_excl["bp_exact"]) - paired.without_candidate.common.bp
    above_unknown_excl = paired.without_candidate.independent.bp - Fraction(unknown_excl["bp_exact"])
    return f"""# Чувствительность дневной оценки к выбору цены

На 19 датах разработки в США за 2019 и 2021 годы проверены 20 спорных закрытий. Для каждого выпуска диапазон образуют сохраненный кандидат и доступные PREV, MEAN5, MED5 и PEERS из R86. Относительное изменение цены в б.п. равно $10^4(P/P_0-1)$, где $P_0$ - предыдущая цена этого выпуска. Цены взяты с точностью публикации R86. У двух ключей недоступны среднее и медиана пяти цен. Для трех выпусков вне списка того же сигнала положительная доля допустима только как условие примера. [Диапазоны](ranges.csv) и [изменения по каждому ориентиру](orientations.csv)

Сравниваем две оценки одного и того же счета с фиксированным предыдущим NAV $V_0$. Разность в б.п. равна $\\sum_i w_i e_i$, где $w_i=q_i P_{{0,i}}/V_0$, $q_i$ - условное количество акций, а $e_i=10^4(P_{{B,i}}-P_{{A,i}})/P_{{0,i}}$. Цены и NAV в формуле доли выражены в одних денежных единицах. Остальные составляющие счета одинаковы и при вычитании сокращаются. Один б.п. соответствует 10 USD при $V_0=100\\,000$ USD

Для общей конвенции обе оценки используют по одному общему методу для всех спорных бумаг дня. Для каждой пары методов, доступных по всему этому составу, считаем оба направления. Максимум достигается при долях по 10% на выпусках с наибольшим положительным $e_i$, не более восьми. Перенос доли от меньшего $e_i$ к большему увеличивает разность, а доля в бумаге с отрицательным $e_i$ уменьшает ее. Для независимого выбора на каждом выпуске берем верх и низ его диапазона и применяем то же правило долей. Эти цены можно выбрать одновременно, поэтому граница достижима. [Дневные границы](bounds.csv), [общие пары](common_pairs.csv) и [достигающие примеры](witnesses.csv)

## Максимумы дневного сдвига

| Статус цены в R86 | Ключей / дат | Общий с кандидатом, б.п. | Независимый с кандидатом, б.п. | Общий без кандидата, б.п. | Независимый без кандидата, б.п. |
| --- | ---: | ---: | ---: | ---: | ---: |
{group_table}

Исключение кандидата снижает обе границы на {result["days_both_bounds_decrease_without_candidate"]} из {result["dates"]} дат. Среди 16 ключей UNKNOWN на каждой дате спорный выпуск один, поэтому общая и независимая границы совпадают. Максимум с кандидатом составляет {unknown_all["bp"].replace(".", ",")} б.п. ({unknown_all["usd"].replace(".", ",")} USD на 100 000 USD) на {unknown_all["date"]}. При исключении кандидата максимум снижается до {unknown_excl["bp"].replace(".", ",")} б.п. и приходится на {unknown_excl["date"]}

## Два выпуска 09.12.2021

Обе цены имеют условный статус CASH_ONLY в R86. Для этой даты архивная сверка остановилась на проверке формата. [Сводка штаба](../../../README.md)

| Выпуск | PREV, центы | CANDIDATE, центы | MEAN5, центы | MED5, центы | PEERS, центы |
| --- | ---: | ---: | ---: | ---: | ---: |
{price_table}

Для каждого выпуска указаны переход между методами, доля от предыдущего NAV и вклад в сдвиг оценки счета в б.п.

| Сценарии | Выбор методов | Первый выпуск | Второй выпуск | Сдвиг, б.п. | Сдвиг, USD на 100 000 USD |
| --- | --- | --- | --- | ---: | ---: |
{example_table}

При общей замене CANDIDATE на PEERS и долях по 10% второй выпуск дает вклад {ru(offset)} б.п., суммарный сдвиг составляет {ru(equal_at_cap)} б.п. Нулевая доля второго выпуска дает больший сдвиг и достигает общей границы. При независимом выборе максимума и минимума для каждой бумаги оба вклада положительны. В этом случае 09.12.2021 дает максимум по 19 датам

Общая граница на парной дате ниже максимума по 16 ключам UNKNOWN на {ru(below_unknown)} б.п., независимая выше на {ru(above_unknown)} б.п. После исключения кандидата общий сдвиг ниже соответствующего максимума UNKNOWN на {ru(below_unknown_excl)} б.п., независимый выше на {ru(above_unknown_excl)} б.п.

Границы описывают только перечисленные сценарии и округлены вверх до шести знаков. Покрытие истинной цены неизвестно. Область применения ограничена чувствительностью отдельных дневных наблюдений. Годовой риск требует отдельной совместной траектории
"""
