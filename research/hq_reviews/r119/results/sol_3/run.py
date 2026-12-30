"""Детерминированные таблицы непоявления отметки и очередности проверок"""

import csv
import json
import sys
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit import GAP_PRICES, POPULATIONS, SCENARIOS, YEARS, audit


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "UNKNOWN" if value is None else value
                             for key, value in row.items()})


def _key(row):
    return row["years"], row["population"], row["scenario"], row["horizon"], row["price_class"]


def summarize(rates, priority, calendars):
    index = {_key(row): row for row in rates}
    ranking = {_key(row): row for row in priority}
    columns = (
        "total", "returned", "no", "censored", "late_starts", "late_returned", "full_total",
        "full_no_share", "eventual_no_lower_share", "eventual_no_upper_share",
    )
    horizon_12 = [
        dict(years=years, population=pop, scenario=scenario,
             **{k: index[years, pop, scenario, 12, "nonpositive"][k] for k in columns})
        for years in YEARS for pop in POPULATIONS for scenario in SCENARIOS
    ]
    first = [row for row in priority if row["confirmed_no_rank"] == 1 and row["horizon"] in (1, 12)]
    robust = 0
    for row in first:
        competitors = [index[(*_key(row)[:4], price)] for price in GAP_PRICES
                       if price != row["price_class"]]
        robust += row["price_class"] == "absent" and all(
            row["confirmed_no"] > other["no"] + other["censored"] for other in competitors
        )
    return dict(
        status="OK",
        scope="US_R119_AGGREGATE_PAIRS",
        last_positive_mark_close="2021-12",
        calendars=calendars,
        nonpositive_h12=horizon_12,
        train_25_P_late_successes_h12=index[25, "train", "P", 12, "nonpositive"]["late_returned"],
        train_25_P_absent_pairs=index[25, "train", "P", 12, "absent"]["total"],
        absent_returned_in_any_reported_group=any(
            row["price_class"] == "absent" and row["returned"] for row in rates
        ),
        zero_observed_in_any_reported_group=any(
            row["price_class"] == "zero" and row["total"] for row in rates
        ),
        absent_rank_first_with_h1_or_h12=sum(row["price_class"] == "absent" for row in first),
        rankings_with_h1_or_h12=len(first),
        absent_first_even_with_censoring=robust,
        train_25_absent_confirmed_no_share={
            f"{scenario}_h{h}": ranking[25, "train", scenario, h, "absent"][
                "share_of_confirmed_no_across_nonpositive"
            ]
            for scenario in SCENARIOS for h in (1, 12)
        },
        event_type_and_economic_outcome="UNKNOWN",
        rights_amount_and_broker_cash="UNKNOWN",
        actual_portfolio="UNKNOWN",
        market_execution="STOP",
        wind_requests=0,
    )


def _percent(value):
    if value is None:
        return "UNKNOWN"
    exact = Decimal(100 * value.numerator) / Decimal(value.denominator)
    return format(exact, ".2f").replace(".", ",") + "%"


def _ratio(row):
    return f"{row['no']}/{row['full_total']} ({_percent(row['full_no_share'])})"


def _section(rates, priority, calendars, summary):
    idx = {_key(row): row for row in rates}
    ranked = {_key(row): row for row in priority}
    main = idx[25, "train", "P", 12, "nonpositive"]
    blank_1 = idx[25, "train", "P", 1, "blank"]
    blank_12 = idx[25, "train", "P", 12, "blank"]
    quote_1 = idx[25, "train", "P", 1, "quote"]
    quote_12 = idx[25, "train", "P", 12, "quote"]
    positive = idx[25, "train", "P", 12, "positive"]
    absent_p1 = ranked[25, "train", "P", 1, "absent"]
    absent_p12 = ranked[25, "train", "P", 12, "absent"]
    absent_q1 = ranked[25, "train", "Q", 1, "absent"]
    absent_q12 = ranked[25, "train", "Q", 12, "absent"]
    p60_50 = {row["population"]: row["first_month"] for row in calendars if row["years"] == 50}

    selected = [idx[25, pop, scenario, h, "nonpositive"]
                for pop in ("train", "current") for scenario in SCENARIOS for h in (1, 3, 12)]
    labels = {"train": "train", "current": "current и common"}
    all_rows = "\n".join(
        f"| {labels[row['population']]} | {row['scenario']} | {row['horizon']} | {row['total']} | "
        f"{row['returned']} | {row['no']} | {row['censored']} | "
        f"{_percent(row['not_observed_yet_share_all'])} | "
        f"{_percent(row['eventual_no_lower_share'])} - {_percent(row['eventual_no_upper_share'])} | "
        f"{_ratio(row)} |"
        for row in selected
    )
    class_rows = "\n".join(
        f"| {row['price_class']} | {row['total']} | {row['returned']} | {row['no']} | {row['censored']} | "
        f"{_percent(row['not_observed_yet_share_all'])} | {_ratio(row) if row['full_total'] else 'UNKNOWN'} |"
        for row in [idx[25, "train", "P", 12, price]
                    for price in ("absent", "blank", "zero", "quote", "positive")]
    )
    long_rows = "\n".join(
        f"| {years} | " + " | ".join(_ratio(idx[years, pop, "Q", 12, "nonpositive"])
                                   for pop in POPULATIONS) + " |"
        for years in YEARS
    )
    return f"""### Срок наблюдения за разрывом и приоритет проверки выпуска

Единица анализа - неполная пара выпуска и месяца, вес единица. Для train используются разные пары с девятью месяцами строгой предыстории на объединении учебных окон, для current и common пары текущего состава с 60 месяцами истории. Common ограничен датами с доступным учебным окном. Выборки пересекаются и считаются отдельно. Сценарий P включает все неполные строгие пары, Q оставляет неполные при допущении котировочных оценок. Следующие отметки наблюдаются только по декабрь 2021 года

Возврат означает первую положительную отметку после месяца без положительной конечной цены. NO означает проверенное полное окно без возврата. Цензура означает, что окно закончилось у границы данных до нужного срока без найденной отметки. При общем числе N доля пока без отметки равна (NO + C) / N. Доля пар, которые могли бы остаться без возврата к концу срока, лежит между NO / N и (NO + C) / N без допущений о будущем

Из помесячных счетчиков известны все L стартов с неполным календарем. NO всегда относится к полному окну, поэтому поздних возвратов ровно L минус C, полных стартов N минус L. В учебной выборке 1997-2021, сценарий P, при 12 месяцах L = {main['late_starts']}, C = {main['censored']}. Исключаются все {main['late_starts']} поздних стартов, включая {main['late_returned']} успевших вернуться. В классе quote среди поздних стартов наблюдалось {quote_12['late_returned']} ранних возврата. Для полного календаря получается {_ratio(main)} без возврата. Эти счетчики не задают месяц старта или траекторию отдельной бумаги

| Срез 25 лет | Сценарий | Месяцев наблюдения | Все пары | Возврат | NO | Цензура | Пока без отметки | Возможная доля NO | NO в полном календаре |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
{all_rows}

| Конечный статус, train P, 12 месяцев | Пары | Положительная отметка найдена | NO | Цензура | Пока без отметки | NO в полном календаре |
|---|---:|---:|---:|---:|---:|---|
{class_rows}

Для положительного контроля измеряется время до следующей отметки. Среди полных окон контроля без следующей цены осталось {_ratio(positive)}. Случаев с кодом zero в проверенных неполных составах нет, доля по этому классу неопределена. Срок повторного допуска по p9 или p60 из срока возврата цены не следует. У absent известен только факт отсутствия строки в архивной версии на конечную дату, у blank отсутствует поле, у quote есть котировочная оценка

| План, лет | Train Q, NO за 12 месяцев | Current Q, NO за 12 месяцев | Common Q, NO за 12 месяцев |
|---:|---|---|---|
{long_rows}

На плане 50 лет текущий срез начинается {p60_50['current']}, общий {p60_50['common']}, учебные пары начинаются {p60_50['train']}. Более ранние пороги нельзя считать нулевой историей

Приоритет по числу подтвержденных NO у absent сохраняется во всех {summary['rankings_with_h1_or_h12']} сравнениях горизонтов 1 и 12 месяцев, в P и Q. Во всех {summary['absent_first_even_with_censoring']} из них ни один другой класс не обгоняет absent, даже если добавить к его NO все цензурированные случаи. На 25-летнем train к классу absent относятся {summary['train_25_P_absent_pairs']} пары, и все они сохраняются в Q. Его доля среди NO без положительного конца меняется с {_percent(absent_p1['share_of_confirmed_no_across_nonpositive'])} до {_percent(absent_p12['share_of_confirmed_no_across_nonpositive'])} в P и с {_percent(absent_q1['share_of_confirmed_no_across_nonpositive'])} до {_percent(absent_q12['share_of_confirmed_no_across_nonpositive'])} в Q. У blank доля NO среди полных окон P снижается с {_percent(blank_1['full_no_share'])} до {_percent(blank_12['full_no_share'])}, у quote с {_percent(quote_1['full_no_share'])} до {_percent(quote_12['full_no_share'])}. Наблюдение за 12 месяцев сильнее отделяет устойчивое отсутствие архивной отметки от временного пропуска. Источники с котировочной оценкой и пустым полем сначала проверяются на тип цены, единицу и полноту поля. Для отсутствующей строки первая проверка касается покрытия и идентичности выпуска, затем условий возможного прекращения или конвертации. Отсутствие строки само по себе не подтверждает событие

Для будущего счета сначала требуется датированное свидетельство о выпуске или его преемнике, типе действия, дате вступления и условиях возмещения. Применимость к конкретному решению зависит от времени доступности свидетельства. Затем нужны единица старой акции, подтвержденное количество до действия, формула возмещения и даты права и срока. Подтвержденное денежное требование можно вести отдельно от позиции. Переход к расходуемой кассе требует записи о погашении, времени зачисления и правила доступности к моменту подачи. Пока этих фактов нет, событие, право и деньги остаются UNKNOWN. При наличии позиции, зависящей от неизвестного условия, соответствующий переход требует остановки. Сейчас рыночный расчет STOP. Последующие наблюдения не меняют состав прошлых сигналов
"""


def main(repo, output):
    rates, priority, reasons, calendars = audit(repo / "research/hq_reviews/r119/shared")
    summary = summarize(rates, priority, calendars)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (
        ("rates", rates), ("priority", priority), ("end_status", reasons), ("calendars", calendars),
    ):
        _write_csv(output / f"{name}.csv", rows)
    (output / "summary.json").write_text(
        json.dumps(summary, default=str, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(
        _section(rates, priority, calendars, summary), encoding="utf-8"
    )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
