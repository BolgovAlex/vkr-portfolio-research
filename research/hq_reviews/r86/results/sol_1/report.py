"""Детерминированные сводки ошибок, охвата и границ R86"""

from collections import Counter
from fractions import Fraction
from math import ceil

from imputation import ISSUE_CAP, METHODS
from inputs import KEY_NAMES, YEARS
from study import BOTH_YEARS, DateBound, Mask


def decimal(value: Fraction | int | None, *, upward=False) -> str:
    if value is None:
        return ""
    scaled = Fraction(value) * 1_000_000
    ticks = ceil(scaled) if upward else round(scaled)
    whole, rest = divmod(abs(ticks), 1_000_000)
    return f"{'-' if ticks < 0 else ''}{whole}.{rest:06d}"


def ru(value: Fraction | int | None, *, upward=False) -> str:
    return decimal(value, upward=upward).replace(".", ",")


def account_bound_rows(bounds: list[DateBound]) -> list[dict]:
    return [dict(zip(KEY_NAMES[:3], row.session, strict=True), method=row.method,
                 upward_bp=decimal(row.witness.up, upward=True), downward_bp=decimal(row.witness.down, upward=True),
                 absolute_bound_bp=decimal(row.witness.absolute, upward=True), direction=row.witness.direction,
                 upper_codes="|".join(row.witness.up_ids), lower_codes="|".join(row.witness.down_ids))
            for row in sorted(bounds, key=lambda item: (*item.session, item.method))]


def describe_witness(row: DateBound) -> dict:
    witness = row.witness
    return dict(year=row.session[0], signal=row.session[1], date=row.session[2], method=row.method,
                absolute_bp_exact=str(witness.absolute), absolute_bp_upper=decimal(witness.absolute, upward=True),
                upward_bp_exact=str(witness.up), downward_bp_exact=str(witness.down), direction=witness.direction,
                up_codes=witness.up_ids, down_codes=witness.down_ids, witness_weight_per_issue=str(ISSUE_CAP))


def date_summary(coverage, bounds: list[DateBound]) -> dict:
    by_year = {}
    for year in (*YEARS, BOTH_YEARS):
        own = [row for row in coverage if year == BOTH_YEARS or row["year"] == year]
        accepted = sum(row["status"] == "OK" for row in own)
        by_method = {}
        for method in METHODS:
            use = [item for item in bounds if (year == BOTH_YEARS or item.session[0] == year) and item.method == method]
            if not use:
                by_method[method] = {"status": "UNKNOWN"}
                continue
            worst = max(use, key=lambda item: item.witness.absolute)
            average = sum((item.witness.absolute for item in use), start=Fraction(0)) / len(use)
            by_method[method] = dict(status="OK", dates=len(use), worst=describe_witness(worst),
                                     mean_daily_bound_bp=decimal(average))
        by_year[year] = dict(total_dates=len(own), covered_dates=accepted, lost_dates=len(own) - accepted,
                            first_four_close_dates=sum(item["insufficient_history"] > 0 for item in own),
                            by_reason=dict(Counter(item["reason"] for item in own)), by_method=by_method)
    return by_year


def gaps_summary(gaps: list[dict]) -> dict:
    totals = {}
    for year in (*YEARS, BOTH_YEARS):
        selected = [row for row in gaps if year == BOTH_YEARS or row["year"] == year]
        for label, rows in (("ALL", selected), ("FOCUS", [row for row in selected if row["focus"]])):
            totals[f"{year}/{label}"] = dict(gaps=len(rows),
                                           **{m: sum(row[f"{m.lower()}_cents"] is not None for row in rows) for m in METHODS})
    return totals


def fmt_json(row):
    return {key: decimal(value) if isinstance(value, Fraction) else value for key, value in row.items()}


def section(errors, deltas, gaps, full, bounds: list[DateBound], masks: list[Mask]):
    common = {(row["year"], row["sample"], row["method"]): row for row in errors if row["comparison"] == "ALL3"}
    comparisons = {(row["year"], row["sample"], row["reference"]): row for row in deltas}
    metric_rows = []
    labels = {"ALL": "Все", "EVENT": "Событие по выпуску", "NO_EVENT": "Без события по выпуску"}
    for year in (*YEARS, BOTH_YEARS):
        year_label = "Оба года" if year == BOTH_YEARS else year
        for group, label in labels.items():
            previous, mean, median = (common[year, group, method] for method in METHODS)
            metric_rows.append(f'| {year_label} | {label} | {median["common"]} из {median["known"]} | '
                               f'{ru(previous["mae_bp"])} | {ru(mean["mae_bp"])} | {ru(median["mae_bp"])} |')
    metrics_table = "\n".join(metric_rows)

    aggregate = full[BOTH_YEARS]
    coverage_lines = []
    for year in (*YEARS, BOTH_YEARS):
        summary = full[year]
        reasons = summary["by_reason"]
        year_label = "Оба года" if year == BOTH_YEARS else year
        coverage_lines.append(f'| {year_label} | {summary["covered_dates"]} из {summary["total_dates"]} | '
                              f'{reasons.get("TRUTH_MISSING", 0)} | {reasons.get("HISTORY_MISSING", 0)} | '
                              f'{reasons.get("TRUTH_AND_HISTORY_MISSING", 0)} |')
    coverage_table = "\n".join(coverage_lines)
    maximum = max((row for row in bounds if row.method == "MED5"), key=lambda row: row.witness.absolute)
    this_day = {row.method: row.witness for row in bounds if row.session == maximum.session}
    direction = maximum.witness.direction
    witnesses = maximum.witness.up_ids if direction == "UP" else maximum.witness.down_ids
    sample = next(mask for mask in masks if mask.row.key[:3] == maximum.session
                  and mask.row.key[-1] == witnesses[0])
    prices = sample.row.prior.prices()
    base_difference = comparisons[BOTH_YEARS, "ALL", "PREV"]
    mean_difference = comparisons[BOTH_YEARS, "ALL", "MEAN5"]
    event_exception = comparisons["2019", "EVENT", "MEAN5"]
    median_error, previous_error = sample.errors["MED5"], sample.errors["PREV"]
    if median_error is None or previous_error is None:
        raise AssertionError("у достигающего примера нет общей ошибки")
    stock_delta = abs(median_error) - abs(previous_error)
    direction_text = "Завышение" if direction == "UP" else "Занижение"

    return f"""# Медиана пяти закрытий и ошибка оценки счета

Для каждого из 17 677 известных условных закрытий США по очереди скрыта цена целевого выпуска. PREV берет непосредственно предшествующую цену. MEAN5 и MED5 берут среднее и медиану пяти непосредственно предшествующих слотов. История начинается с условной отметки сигнала и ограничена своим окном. Любой пропущенный слот из нужной истории оставляет оценку недоступной. Контрольные PREV и сумма для MEAN5 совпали с таблицей штаба на всех 18 085 ключах, включая строки без цены. [Хронология опыта](../../../MASK.md) и [ошибки по каждой маске](mask_deltas.csv)

Для выпуска $i$ знаковая ошибка в б.п. равна $e_i=10^4(\\widehat P_i/P_i-1)$, где $P_i$ скрытая цена. Средняя абсолютная ошибка дает каждой маске один голос. Событие определяется по записи того же выпуска и даты. В таблице общий набор трех методов, по которому доступны обе попарные сверки

| Старт | Маски | Общие из известных | PREV, б.п. | MEAN5, б.п. | MED5, б.п. |
| --- | --- | ---: | ---: | ---: | ---: |
{metrics_table}

На общих ключах MED5 увеличивает среднюю абсолютную ошибку относительно PREV на {ru(base_difference["mean_delta_abs_bp"])} б.п., относительно MEAN5 на {ru(mean_difference["mean_delta_abs_bp"])} б.п. У одной бумаги с истинной долей 10% это соответственно {ru(base_difference["mean_delta_abs_account_bp"])} и {ru(mean_difference["mean_delta_abs_account_bp"])} б.п. стоимости счета. В 2019 году для {event_exception["common"]} масок с событием MED5 уменьшает ошибку относительно MEAN5 на {ru(-event_exception["mean_delta_abs_bp"])} б.п. PREV сохраняет меньшую ошибку и в этой группе. [Распределения, доступность и сравнение](errors.csv) и [парные разности](pair_deltas.csv)

## Одновременное скрытие цен 16 выпусков

При долях $w_i$ по истинным ценам вклад замены цен в ошибку счета равен $\\sum_i w_i e_i$. Для положительного направления масса до 80% распределяется по 10% на восемь наибольших положительных ошибок. Для отрицательного направления берутся до восьми наибольших модулей отрицательных ошибок. При меньшем числе ошибок нужного знака возможна меньшая сумма долей. Перенос доли к более крайней ошибке того же знака увеличивает значение до достижения индивидуального лимита. Большее из двух направлений дает точную достигаемую границу модуля. При расчете двух направлений ошибки разных знаков не складываются

| Старт | Полная дата из всех | Нет только истины | Нет только истории | Нет истины и истории |
| --- | ---: | ---: | ---: | ---: |
{coverage_table}

Потеряно {aggregate["lost_dates"]} дат. На {aggregate["first_four_close_dates"]} датах окно содержит меньше пяти предшествующих слотов для активных выпусков. Для общей выборки из {aggregate["covered_dates"]} дат максимумы границы PREV, MEAN5 и MED5 равны примерно {ru(Fraction(aggregate["by_method"]["PREV"]["worst"]["absolute_bp_exact"]))}, {ru(Fraction(aggregate["by_method"]["MEAN5"]["worst"]["absolute_bp_exact"]))} и {ru(maximum.witness.absolute)} б.п. от истинной стоимости счета. Средние дневные границы равны соответственно {aggregate["by_method"]["PREV"]["mean_daily_bound_bp"].replace(".", ",")}, {aggregate["by_method"]["MEAN5"]["mean_daily_bound_bp"].replace(".", ",")} и {aggregate["by_method"]["MED5"]["mean_daily_bound_bp"].replace(".", ",")} б.п. [Охват по датам](account_coverage.csv)

На {maximum.session[2]} в окне {maximum.session[1]} получен максимум для MED5. {direction_text} на границе достигается при долях по 10% в выпусках {", ".join(witnesses)}. В этот день границы трех методов равны примерно {ru(this_day["PREV"].absolute)}, {ru(this_day["MEAN5"].absolute)} и {ru(this_day["MED5"].absolute)} б.п. Для {sample.row.key[-1]} скрытое закрытие равно {sample.row.truth_cents} центам, оценки PREV и MED5 равны {prices["PREV"]} и {prices["MED5"]} центам. Замена PREV на MED5 добавляет {ru(stock_delta)} б.п. абсолютной ошибки акции и {ru(stock_delta * ISSUE_CAP)} б.п. ошибки счета при истинной доле 10%. [Границы и достигающие наборы](account_bounds.csv)

Один цент при цене 10 USD дает 10 б.п. ошибки акции, а при цене 100 USD дает 1 б.п. Ошибка в 1% в обоих случаях означает 100 б.п. ошибки акции и 10 б.п. стоимости счета при доле 10%. Центовая метрика измеряет абсолютный шаг цены, относительная метрика сохраняет сопоставимый вклад при одинаковой доле

Для {gaps["BOTH/ALL"]["MED5"]} из {gaps["BOTH/ALL"]["gaps"]} действительных пропусков CLOSE удалось вычислить MED5. У всех пропусков контрольная цена и ошибка остаются UNKNOWN. В наблюдаемом наборе маски используют пересекающуюся историю. Оценки относятся к скрытым условным ценам поставщика, а граница счета к заданным лимитам на истинные доли. [Действительные пропуски](gaps.csv)
"""
