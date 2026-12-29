"""Вывод для ВКР и сводка с точными знаменателями"""

from collections import Counter
from fractions import Fraction

from inputs import MANIFEST_HASH, REVISION, YEARS, ObservedDay
from missing import METRICS, DayBounds
from order import CONTRASTS, CRITERIA, DENOMINATOR, HALF_NUMERATOR, MODELS, Graph
from study import (BP, CHANGE_DATE, COHORTS, PANELS, WEIGHTINGS, DayScores, Deletion, ReturnCounts,
                   accuracy, average_return, mean, ordering_change, pair_kind, return_delta, subset)
from tables import decimal, exact


def ru(value: Fraction | int | None) -> str:
    return decimal(value).replace(".", ",") if value is not None else "UNKNOWN"


def graph_summary(graphs: list[Graph]) -> dict:
    output = {}
    for model in MODELS:
        rows = [graph for graph in graphs if graph.model == model]
        cases = {}
        for year in COHORTS:
            eligible = [row for row in rows if year == "ALL" or row.day.key[0] == year]
            cases[year] = dict(dates=len(eligible), triples=sum(row.triples for row in eligible),
                               strict_cycles=sum(row.strict_cycles for row in eligible),
                               triples_with_tie=sum(row.with_tie for row in eligible),
                               strict_transitive=sum(row.strict_transitive for row in eligible),
                               strict_winners=sum(row.winner is not None for row in eligible),
                               winners_at_max_mean=sum(row.winner in row.max_mean for row in eligible))
        ordered = [row for row in rows if row.strongest is not None]
        strongest = max(ordered, key=lambda row: row.strongest.margin if row.strongest else 0, default=None)
        example = None
        if strongest is not None and (cycle := strongest.strongest) is not None:
            example = dict(year=strongest.day.key[0], signal=strongest.day.key[1], ordinals=list(cycle.order),
                           securities=[strongest.day.securities[i - 1] for i in cycle.order],
                           edge_numerators=list(cycle.wins), denominator=DENOMINATOR,
                           min_margin=decimal(Fraction(cycle.margin, DENOMINATOR)),
                           min_margin_exact=str(Fraction(cycle.margin, DENOMINATOR)))
        output[model] = dict(by_year=cases, strongest=example)
    return output


def deletion_summary(deleted: list[Deletion]) -> dict:
    out = {}
    for year in COHORTS:
        rows = [row for row in deleted if row.year == year]
        by_contrast = {}
        for i, (name, _, _) in enumerate(CONTRASTS):
            effects = [(row.security_id, *row.differences[i]) for row in rows]
            observed = [(value, sid) for sid, _, value in effects if value is not None]
            minimum = min(observed, default=None)
            maximum = max(observed, default=None)
            by_contrast[name] = dict(removed_cases=len(effects),
                                     difference_min=decimal(minimum[0]) if minimum else "",
                                     difference_max=decimal(maximum[0]) if maximum else "",
                                     difference_min_exact=str(minimum[0]) if minimum else "",
                                     difference_max_exact=str(maximum[0]) if maximum else "",
                                     min_removal=minimum[1] if minimum else "",
                                     max_removal=maximum[1] if maximum else "",
                                     statuses=dict(Counter(ordering_change(old, new) for _, old, new in effects)))
        out[year] = by_contrast
    return out


def accuracy_summary(scores: list[DayScores]) -> dict:
    return {
        year: {panel: {weighting: {method: exact(accuracy(subset(scores, year, panel), i, weighting))
                                   for i, method in enumerate(CRITERIA)} for weighting in WEIGHTINGS}
               for panel in PANELS}
        for year in COHORTS
    }


def conflict_summary(rows: list[ReturnCounts]) -> dict:
    out = {}
    for model in MODELS:
        scopes = {}
        for scope in ("ALL_PAIRS", "STRICT_CONFLICT"):
            group = [row for row in rows if row.model == model and row.scope == scope]
            effect, used = average_return(group, "DATE_EQUAL")
            positive, _ = average_return(group, "DATE_EQUAL", "positive_gain")
            negative, _ = average_return(group, "DATE_EQUAL", "negative_gain")
            scopes[scope] = dict(forecast_pairs=sum(row.total for row in group), known_pairs=sum(row.known for row in group),
                                 unknown_pairs=sum(row.unknown for row in group),
                                 no_horizon_pairs=sum(row.no_horizon for row in group), dates_used=len(used),
                                 probability_better=sum(row.yes for row in group), mean_better=sum(row.no for row in group),
                                 equal=sum(row.equal for row in group), mean_bp=decimal(effect),
                                 positive_contribution_bp=decimal(positive), negative_contribution_bp=decimal(negative),
                                 status="OK" if effect is not None else "NO_COMPARISONS")
        out[model] = scopes
    return out


def missing_ranges(bounds: list[DayBounds]) -> dict:
    return {metric: dict(low=exact(mean([row.extrema[i].low for row in bounds])),
                         high=exact(mean([row.extrema[i].high for row in bounds])))
            for i, metric in enumerate(METRICS)}


def conflict_example(days: list[ObservedDay]) -> dict | None:
    possible = [(day, pair) for day in days for pair in day.pairs if pair.actual is not None
                and pair_kind(pair.forecast.directions[1], pair.forecast.directions[3]) == "STRICT_CONFLICT"]
    pair_data = max(possible, key=lambda row: (abs(row[1].forecast.counts[1] - HALF_NUMERATOR),
                                               abs(row[1].forecast.means[1])), default=None)
    if pair_data is None:
        return None
    day, pair = pair_data
    i, j = pair.forecast.key[4:6]
    _, bprob, _, bmean = pair.forecast.directions
    sides = {1: i, -1: j}
    yi, yj = pair.returns
    return dict(signal=day.forecast.key[1], year=day.forecast.key[0], entry=day.entry, exit=day.exit,
                security_i=i, security_j=j, probability_choice=sides[bprob], mean_choice=sides[bmean],
                b_i_win_probability=decimal(Fraction(pair.forecast.counts[1], DENOMINATOR)),
                b_i_win_probability_exact=str(Fraction(pair.forecast.counts[1], DENOMINATOR)),
                b_i_minus_j_mean_gap_bp=decimal(BP * pair.forecast.means[1]),
                realized_i_bp=decimal(BP * yi if yi is not None else None),
                realized_j_bp=decimal(BP * yj if yj is not None else None),
                probability_minus_mean_realized_bp=decimal(return_delta(pair, 1)))


def summary(days: list[ObservedDay], scores: list[DayScores], returns: list[ReturnCounts], graphs: list[Graph],
            bounds: list[DayBounds], deleted: list[Deletion], hashes: dict[str, str]) -> dict:
    statuses = Counter(pair.status for day in days for pair in day.pairs)
    observed_dates = sum(day.known > 0 for day in scores)
    full_dates = sum(day.known == day.total for day in scores)
    return dict(status="OK", market_use="STOP", missing_outcomes="UNKNOWN", input_revision=REVISION,
                declared_input_manifest_sha256=MANIFEST_HASH, inputs=hashes, forecasts=sum(statuses.values()),
                forecast_dates=len(days), observed_dates=observed_dates, complete_dates=full_dates,
                counts_by_status=statuses, scores=accuracy_summary(scores), returns=conflict_summary(returns),
                graphs=graph_summary(graphs), proved_direction_bounds=missing_ranges(bounds),
                deletions=deletion_summary(deleted), conflict_example=conflict_example(days))


def percent(value: str) -> str:
    return ru(100 * Fraction(value)) if value else "UNKNOWN"


def strongest_text(value: dict | None) -> str:
    if value is None:
        return "Строгих циклов нет"
    labels = " → ".join([*value["securities"], value["securities"][0]])
    edges = " / ".join(f"{n}/{value['denominator']}" for n in value["edge_numerators"])
    return f'{value["signal"]}, {labels}. Вероятности ребер {edges}, минимальный отрыв {percent(value["min_margin_exact"])} п.п.'


def section(data: dict, scores: list[DayScores]) -> str:
    direction_rows = []
    for year in COHORTS:
        vals = data["scores"][year]["ALL_SIGNALS"]["DATE_EQUAL"]
        counts = subset(scores, year)
        cells = " | ".join(percent(vals[key]) for key in ("H_PROBABILITY", "H_MEAN", "B_PROBABILITY", "B_MEAN"))
        direction_rows.append(f"| {'Все годы' if year == 'ALL' else year} | {sum(row.known > 0 for row in counts)} | "
                              f"{sum(row.known for row in counts)} | {cells} |")
    direction_table = "\n".join(direction_rows)
    base = data["scores"]["ALL"]["ALL_SIGNALS"]
    excluded = data["scores"]["ALL"]["WITHOUT_2021_08_31"]["DATE_EQUAL"]
    ties = {key: percent(exact(accuracy(scores, i, "DATE_EQUAL", "prediction_ties")))
            for i, key in enumerate(CRITERIA)}
    graph_rows = []
    for model in MODELS:
        graph = data["graphs"][model]
        overall = graph["by_year"]["ALL"]
        graph_rows.append(f'| {model} | {overall["triples"]} | {overall["strict_cycles"]} | {overall["triples_with_tie"]} | '
                          f'{overall["strict_winners"]} | {overall["winners_at_max_mean"]} |')
    graph_table = "\n".join(graph_rows)
    h, b = data["returns"]["H"], data["returns"]["B"]
    conflict = b["STRICT_CONFLICT"]
    example = data["conflict_example"]
    d = data["deletions"]["ALL"]
    bounds = data["proved_direction_bounds"]
    probability_advantage = bounds["B_PROBABILITY_MINUS_H_PROBABILITY"]
    mean_vs_probability = bounds["B_PROBABILITY_MINUS_B_MEAN"]
    return f"""# Как прогноз выбирает между двумя акциями

На каждом из 36 сигналов США за 2019, 2020 и 2021 годы сравниваем все 120 пар 16 доступных выпусков. Направление по среднему задает знак разности ожидаемых простых доходностей. Направление по вероятности задает знак превышения половины в 60 совместных сценариях, с половиной голоса за сценарную ничью. У метода Марковица тот же исторический вход H. Ранжирование по среднему здесь применяется к паре выпусков. [План опыта](../../../PLAN.md)

Исход появляется после первого закрытия за следующим сигналом того же годового старта. Условная доходность равна изменению цены с добавлением валового начисленного права, деленному на цену первого закрытия после исходного сигнала. Из 3 960 пар на 33 завершенных интервалах известны 3 752, у 208 остается UNKNOWN. У 360 пар трех крайних сигналов прогноз есть, полный горизонт отсутствует. [Парные направления и статусы](directions.csv)

## Правильность направления и ничьи

За верный строгий знак начисляется 1, за неверный 0. Ничья прогноза или исхода дает 0,5. В таблице каждая дата имеет равный вес, внутри даты одинаковый вес у известных пар

| Старт | Дат | Известных пар | H вероятность, % | H среднее, % | B вероятность, % | B среднее, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{direction_table}

Истинных ничьих среди известных пар нет. Доля прогнозных ничьих по вероятности составляет {ties["H_PROBABILITY"]}% у H и {ties["B_PROBABILITY"]}% у B. У H все 4 320 разностей средних равны нулю, у B таких равенств нет. При равном весе известных пар B получает {percent(base["PAIR_EQUAL"]["B_PROBABILITY"])}% по вероятности и {percent(base["PAIR_EQUAL"]["B_MEAN"])}% по среднему. На {data["complete_dates"]} полностью известных датах порядок двух критериев B меняется, правильность по вероятности составляет {percent(base["COMPLETE_DATES"]["B_PROBABILITY"])}%, по среднему {percent(base["COMPLETE_DATES"]["B_MEAN"])}%. При исключении даты смены состава {CHANGE_DATE} значения с равным весом дат равны {percent(excluded["B_PROBABILITY"])}% и {percent(excluded["B_MEAN"])}%. [Все знаменатели и доли ничьих](accuracy.csv)

## Когда два правила выбирают разные акции

У H строгих конфликтов нет, потому что среднее всегда дает ничью. У B их {conflict["forecast_pairs"]}, из них {conflict["known_pairs"]} с известным исходом на {conflict["dates_used"]} датах. Выбор по вероятности выигрывает у выбора по среднему в {conflict["probability_better"]} известных конфликтах и уступает в {conflict["mean_better"]}. При равном весе дат положительные различия дают вклад {conflict["positive_contribution_bp"].replace(".", ",")} б.п., отрицательные {conflict["negative_contribution_bp"].replace(".", ",")} б.п. Суммарная разность «вероятность минус среднее» составляет {conflict["mean_bp"].replace(".", ",")} б.п. за один интервал. На всех известных парах разность равна {b["ALL_PAIRS"]["mean_bp"].replace(".", ",")} б.п. у B и {h["ALL_PAIRS"]["mean_bp"].replace(".", ",")} б.п. у H. Для правила с ничьей в этой разности берем среднее реализованных доходностей двух сторон, то есть ожидаемый результат равновероятного выбора. [Сравнение на конфликтах и всех парах](return_summary.csv)

На сигнале {example["signal"]} сравниваются {example["security_i"]} и {example["security_j"]}. Вероятность победы первого выпуска равна {percent(example["b_i_win_probability_exact"])}%, разность средних первого и второго равна {example["b_i_minus_j_mean_gap_bp"].replace(".", ",")} б.п. Критерий вероятности выбирает {example["probability_choice"]}, критерий среднего выбирает {example["mean_choice"]}. За срок {example["entry"]} - {example["exit"]} доходности равны {example["realized_i_bp"].replace(".", ",")} и {example["realized_j_bp"].replace(".", ",")} б.п. соответственно. Разность двух выборов составляет {example["probability_minus_mean_realized_bp"].replace(".", ",")} б.п. Пара выбрана по наибольшему отклонению вероятности от половины среди строгих конфликтов с известным исходом, при равенстве использован модуль разности прогнозных средних

## Циклы и строгий победитель

| Модель | Троек | Строгих циклов | Троек с ничьей | Дат со строгим победителем | Из них победитель максимален по среднему |
| --- | ---: | ---: | ---: | ---: | ---: |
{graph_table}

Цикл H с наибольшим минимальным отрывом наблюдается на {strongest_text(data["graphs"]["H"]["strongest"])} Для B пример на {strongest_text(data["graphs"]["B"]["strongest"])} Графы определяются только прогнозом, поэтому в подсчет входят и сигналы без завершенного интервала. Отрыв измеряется от 1/2 по самому слабому ребру цикла. [Счетчик и примеры по 36 сигналам](cycles.csv)

В одном совместном сценарии три строгих предпочтения цикла одновременно невозможны. При учете половины за равенство сумма голосов по трем ребрам не выше двух. При 20 сценариях каждого из порядков A выше B выше C, B выше C выше A и C выше A выше B каждое ребро цикла имеет вероятность 2/3. Совместное расположение также важно для одной пары. Условные наборы доходностей (3, 2, 1)% и (2, 1, 3)% дают две победы первой бумаги, а перестановка второго набора в (1, 3, 2)% дает одну, при тех же средних обеих бумаг. Для состава портфеля требуются величины доходностей, совместный риск и ограничения веса. Число парных побед определяет только предпочтение в этом опыте

## Устойчивость и границы

При удалении каждого из {d["B_PROBABILITY_MINUS_H_PROBABILITY"]["removed_cases"]} выпусков на всех датах его присутствия B по вероятности сохраняет преимущество над H на известных исходах. Разница находится между {percent(d["B_PROBABILITY_MINUS_H_PROBABILITY"]["difference_min_exact"])} и {percent(d["B_PROBABILITY_MINUS_H_PROBABILITY"]["difference_max_exact"])} п.п. B по среднему сохраняет преимущество над B по вероятности при каждом таком удалении. Для сравнения двух критериев H знак меняется в {d["H_PROBABILITY_MINUS_H_MEAN"]["statuses"].get("DIFFERENT", 0)} случаях. [Удаление выпусков](deletions.csv)

При дополнении неизвестных исходов каждая отсутствующая доходность одна на выпуск и дату для всех пар, от -100% до любого конечного положительного значения. Знаки зависят лишь от порядка. Для каждой даты перебраны равенства, промежутки между известными исходами и область выше максимума. При двух неизвестных в каждом промежутке проверены их равенство и оба относительных порядка. Разность правильности B и H по вероятности лежит между {percent(probability_advantage["low"])} и {percent(probability_advantage["high"])} п.п., а разность «вероятность минус среднее» для B между {percent(mean_vs_probability["low"])} и {percent(mean_vs_probability["high"])} п.п. Интервалы допускают оба порядка. [Границы и достигающие подстановки](missing_bounds.csv)

Область вывода ограничена условными месячными исходами на трех годах разработки. Пары на одной дате и записи одного выпуска зависимы. Границы описывают допустимые порядки пропущенных исходов, а преимущество портфельной стратегии остается UNKNOWN
"""
