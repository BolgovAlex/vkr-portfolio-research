"""Детерминированная сдача задержек повторного допуска R119."""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from study import COUNT_FIELDS, HORIZONS, POPULATIONS, YEARS, analyze


TASK = Path("research/hq_reviews/r119")
BASE = "45590d3fb4777c0f23d5be214fbb85172a18133d"
FIELDS = {
    "admission": (
        "years population scenario end_price target horizon history_min_months minimum_if_end_status_known "
        "delay_status share_status " + " ".join(COUNT_FIELDS) +
        " hit_share_lower hit_share_upper censor_only_share_upper mean_lower mean_upper extra_lower extra_upper gain_using_short gain_using_end"
    ),
    "price_controls": "years population scenario end_price horizon n yes no censored share_lower share_upper",
    "calendar": (
        "target horizon last_observed_close min_positive_end min_nonpositive_end "
        "last_origin_positive last_origin_nonpositive last_origin_full_window"
    ),
    "cohorts": "years population target first_decision decision_months first_origin last_origin origin_months",
}


def load_inputs(repo):
    shared = repo / TASK / "shared"
    scope = json.loads((shared / "scope.json").read_text(encoding="utf-8"))
    follow = shared / "follow.csv"
    if hashlib.sha256(follow.read_bytes()).hexdigest() != scope["public"]["follow.csv"]:
        raise ValueError("Хеш follow.csv отличается от описи штаба")
    with follow.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream)), scope


def main_rows(analysis):
    selected = (row for row in analysis["admission"] if row["end_price"] == "ALL")
    return {(row["years"], row["population"], row["scenario"], row["horizon"]): row for row in selected}


def summarize(analysis, scope, follow_count, manifest):
    cohort = main_rows(analysis)
    focus_fields = (
        "population", "target", "scenario", "horizon", "n", "yes", "no", "censored", "observed_sum",
        "hit_by_h_upper", "hit_share_lower", "hit_share_upper", "mean_lower", "mean_upper", "extra_lower", "extra_upper",
        "at_history_min", "after_history_min", "at_end_specific_min", "after_end_specific_min", "censored_checked_short",
    )
    focus = [{field: row[field] for field in focus_fields} for key, row in cohort.items() if key[0] == 25]
    high = []
    for (years, population, scenario, horizon), row in cohort.items():
        if horizon == HORIZONS[row["target"]][-1]:
            high.append(dict(years=years, population=population, scenario=scenario, horizon=horizon, n=row["n"],
                             hit_share_lower=row["hit_share_lower"], hit_share_upper=row["hit_share_upper"],
                             mean_lower=row["mean_lower"], mean_upper=row["mean_upper"]))
    return dict(
        base=BASE, input_manifest_sha256=manifest, source_follow_sha256=scope["public"]["follow.csv"],
        input_frequency_rows=follow_count,
        last_admission_close=scope["last_admission_close"], last_price_close=scope["last_price_close"],
        focus_25=focus, longest_followup_by_cohort=high,
        restrictions=dict(actual_portfolio=scope["actual_portfolio"], price_history_availability="UNKNOWN",
                          further_wait_beyond_cutoff="UNKNOWN", execution_and_cash="UNKNOWN", market_run="STOP",
                          wind_requests=scope["wind_requests"]),
    )


def rounded(value: Fraction | int | None, factor=1):
    if value is None:
        return "UNKNOWN"
    scaled = Decimal(value.numerator) * factor / Decimal(value.denominator)
    return f"{scaled:.2f}".replace(".", ",")


def interval(a, b, factor=1):
    lo, hi = rounded(a, factor), rounded(b, factor)
    return lo if lo == hi else f"{lo} - {hi}"


def section(analysis, summary):
    main = main_rows(analysis)
    details = []
    scales = []
    for population in ("train", "current"):
        target = POPULATIONS[population]
        for scenario in ("P", "Q"):
            for h in HORIZONS[target]:
                r = main[25, population, scenario, h]
                rate = interval(r["hit_share_lower"], r["hit_share_upper"], 100)
                mean = interval(r["mean_lower"], r["mean_upper"])
                details.append(
                    f'| {population} ({target}) | {scenario} | {h} | {r["yes"]}/{r["n"]} | {r["censored"]}'
                    f' | {rate} | {mean} | {r["at_history_min"]} / {r["after_history_min"]} |'
                )
    for year in YEARS:
        for population, target in POPULATIONS.items():
            h = HORIZONS[target][-1]
            p, q = (main[year, population, scenario, h] for scenario in ("P", "Q"))
            p_rate = interval(p["hit_share_lower"], p["hit_share_upper"], 100)
            q_rate = interval(q["hit_share_lower"], q["hit_share_upper"], 100)
            scales.append(f'| {year} | {population} | {h} | {p["n"]} | {p_rate} | {q["n"]} | {q_rate} |')
    tr_short = main[25, "train", "P", 12]
    tr_long = main[25, "train", "P", 60]
    curr_short = main[25, "current", "P", 60]
    curr_long = main[25, "current", "P", 120]
    source_prices = [row for row in analysis["price_controls"] if
                     (row["years"], row["population"], row["scenario"], row["horizon"]) == (25, "train", "P", 12)]
    price_gap = next(row for row in source_prices if row["end_price"] == "NOT_POSITIVE")
    admission_gap = next(row for row in analysis["admission"] if
                         (row["years"], row["population"], row["scenario"], row["horizon"], row["end_price"]) ==
                         (25, "train", "P", 12, "NOT_POSITIVE"))
    common_50 = main[50, "common", "P", 120]
    current_50 = main[50, "current", "P", 120]
    return f"""# Повторный допуск выпуска после неполного месяца

На закрытии через j месяцев после разрыва месяца s проверяется состав пакета s+j+1. Для p9 нужно девять, для p60 - 60 полностью наблюдаемых строгих месяцев перед этим сигналом. Если j меньше порога, в предысторию еще входит неполный месяц s. Если к концу s отсутствует положительная цена, следующий месяц также теряет строгую начальную цену. Нижняя граница в этом случае увеличивается до 10 месяцев для p9 и до 61 для p60. Фактический допуск требует также прохождения full, в том числе 253 положительных цен подряд. Опубликованных счетчиков недостаточно для проверки этого условия на отдельных будущих датах

Последнее закрытие для проверки состава - {summary["last_admission_close"]}, поскольку оно относится к декабрьскому пакету. Для проверки положительной цены доступно и закрытие {summary["last_price_close"]}. Если конечная цена положительна, последние месяцы разрыва с наблюдаемым минимальным сроком - февраль 2021 для p9 и ноябрь 2016 для p60. При отсутствии положительной конечной цены граница сдвигается на январь 2021 и октябрь 2016 соответственно

## Границы по частотам

Для горизонта h знаменатель N равен сумме YES, NO и CENSORED. YES означает найденный срок j до h, NO - полное окно без повторного допуска. Для цензурированной пары известна лишь нижняя граница L, заданная историей, статусом цены на конце и уже проверенным окном. Нижняя граница доли равна YES/N. Верхняя добавляет только цензурированные пары с L не позже h

Среднее вычисляется для min(T,h), где T - срок допуска. Наблюдавшиеся j входят с их частотами, для NO время равно h. Цензурированная пара вносит от min(L,h) до h. При общем календарном обрыве все цензурированные на коротком горизонте остаются цензурированными на длинном. Разность численностей цензуры достоверно прошла короткий горизонт h0 без допуска, поэтому для нее L не меньше h0+1. На основном окне в train это {tr_long["censored_checked_short"]} пар при h0 = 12, в current - {curr_long["censored_checked_short"]} при h0 = 60. Границы с ненулевой шириной консервативны. Их острота при фактической полноте историй и индивидуальных сроках наблюдения не установлена

## Основной план 1997-2021

P включает все строгие разрывы, Q - только q=0 после исключения случаев с полной цепочкой при котировочной оценке. В обеих выборках повторный допуск проверяется по строгой истории. Колонка справа разделяет наблюдавшиеся попадания ровно через 9 или 60 месяцев и более поздние

| Выборка | Сценарий | h, мес. | Найдено / N | Цензура | Доля, % | Среднее, мес. | Ровно в порог / позднее |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(details)}

На горизонте 60 месяцев в current доля P ограничена {curr_short["yes"]}/{curr_short["n"]} снизу и {curr_short["hit_by_h_upper"]}/{curr_short["n"]} сверху. Учет известного статуса конечной цены снижает верхнюю границу с {rounded(curr_short["censor_only_share_upper"], 100)}% до {rounded(curr_short["hit_share_upper"], 100)}%. Из {curr_short["censored"]} цензурированных пар только {curr_short["hit_by_h_upper"] - curr_short["yes"]} могли вернуться к 60-му месяцу при неизменных входах. После учета отсутствующей положительной начальной цены остальные остаются цензурированными в исходной таблице, хотя допуск в этом горизонте невозможен. Обрезанное среднее здесь точно 60 месяцев. При h = 120 в P найдено {curr_long["at_end_specific_min"]} допусков ровно на нижней границе с учетом статуса конца и {curr_long["after_end_specific_min"]} позднее. После вычета обязательной истории дополнительное обрезанное ожидание составляет от {rounded(tr_long["extra_lower"])} до {rounded(tr_long["extra_upper"])} месяца для train при h = 60 и от {rounded(curr_long["extra_lower"])} до {rounded(curr_long["extra_upper"])} для current при h = 120

Для p9 в P найдено {tr_short["at_history_min"]} случаев ровно через девять месяцев и {tr_long["yes"]} позже к h = 60. Среди {price_gap["n"]} исходных train-пар без положительной конечной цены у {price_gap["yes"]} наблюдалась первая положительная отметка к 12-му месяцу. Повторный допуск p9 к этому же сроку подтвержден у {admission_gap["yes"]} пар исходной группы. Совместное распределение времени появления цены и допуска к истории неизвестно

## Четыре горизонта плана

| План, лет | Выборка | Длинное наблюдение, мес. | N в P | Доля P, % | N в Q | Доля Q, % |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
{chr(10).join(scales)}

В планах на 25, 35 и 40 лет current и common совпадают по календарю. В плане на 50 лет у current {current_50["n"]} разрывов P, у common {common_50["n"]}. Разница возникает на первых десяти месяцах доступного p60 до появления общего с учебными окнами календаря

На сигнале программа допускает выпуск после проверки full и фактической длины непрерывной строгой предыстории. Возврат цены служит наблюдением для оценки. Закрытие старой позиции требует отдельного свидетельства о количестве, цене исполнения и расчете. Действительный срок для цензурированных выпусков, фактическое исполнение и денежный исход остаются UNKNOWN. Рыночный прогон имеет статус STOP
"""


def write_result(repo, output):
    rows, scope = load_inputs(repo)
    analysis = analyze(rows, scope)
    manifest = hashlib.sha256((repo / TASK / "sol_2.sha256").read_bytes()).hexdigest()
    result = summarize(analysis, scope, len(rows), manifest)
    output.mkdir(parents=True, exist_ok=True)
    for name, fields in FIELDS.items():
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields.split(), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: "UNKNOWN" if value is None else value for key, value in row.items()}
                             for row in analysis[name])
    (output / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True,
                                                    default=str) + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(analysis, result), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    write_result(args.repo, args.output)


if __name__ == "__main__":
    main()
