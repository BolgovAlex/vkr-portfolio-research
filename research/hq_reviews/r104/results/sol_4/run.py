"""Публичный повтор R104 Sol 4 на учебной ленте и архивных агрегатах."""

import argparse
import csv
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lags import lag_statistics, median_tail_examples, read_lag_groups, reconcile_months
from stress import (
    contract_examples, execute_trials, execution_summary, next_quotes, prepare_trials,
    tick_decomposition, tick_thresholds,
)

R104 = Path("research/hq_reviews/r104")
R103 = R104.with_name("r103")
BASE = "abe9b4b8effe32f02f5b290f4a19a17b3858c54e"


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_output(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_output(out, name, value):
    (out / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def synthetic_outputs(root):
    signals = {
        "FLAT": read_rows(root / R103 / "shared/test_signal.csv"),
        "MOVING": read_rows(root / R104 / "shared/signal.csv"),
    }
    expected = [f"{year:04d}-{month:02d}" for year in range(1997, 2022) for month in range(1, 13)]
    plans = {}
    for mode, rows in signals.items():
        if [row["month"] for row in rows] != expected:
            raise ValueError(f"STOP неполная 300-месячная учебная ось {mode}")
        plans[mode] = prepare_trials(mode, rows)

    later = {
        "FLAT": next_quotes(read_rows(root / R103 / "shared/test_later.csv")),
        "MOVING": next_quotes(read_rows(root / R104 / "shared/later.csv")),
    }
    outcomes = [trial for mode in plans for trial in execute_trials(plans[mode], later[mode])]
    return outcomes, execution_summary(outcomes), tick_decomposition(outcomes)


def displayed(value, multiplier=1):
    return f"{float(multiplier * Fraction(value)):.2f}".replace(".", ",")


def formatted_int(value):
    return f"{int(value):,}".replace(",", " ")


def render_section(summary):
    experiment = summary["synthetic"]
    archive = summary["archive"]
    by_mode = {(row["mode"], row["band"]): row for row in experiment["all_submissions"]}
    flat = by_mode["FLAT", "10_BP"]
    moving = by_mode["MOVING", "10_BP"]
    moving_cent = by_mode["MOVING", "ONE_CENT"]
    moving_ranges = {row["relative_allowed_ticks"]: row for row in experiment["tick_ranges"] if row["mode"] == "MOVING"}
    extra_misses = moving_ranges[0]["miss_10bp_only"]
    avoided_misses = moving_ranges[2]["miss_1cent_only"]
    comparison = "\n".join(
        f"| {row['mode']} | {row['band']} | {row['submitted']} | {row['adverse_offer_count']} | "
        f"{row['limit_miss_count']} | {displayed(row['limit_miss_fraction_submitted'], 100)}% | "
        f"{displayed(row['mean_positive_offer_bp_per_submission'])} | {formatted_int(row['fee_micro'])} |"
        for row in by_mode.values()
    )
    tick_breakdown = "\n".join(
        f"| {row['mode']} | {row['relative_allowed_ticks']} | {row['paired_submissions']} | "
        f"{row['miss_10bp_only']} | {row['miss_1cent_only']} | {row['miss_difference_10bp_minus_1cent']:+d} |"
        for row in experiment["tick_ranges"]
    )
    carry_rows = {(row["membership"], row["max_lag_sessions"]): row for row in archive["coverage"]}
    lag_rows = {row["membership"]: row for row in archive["lag_summary"]}
    labels = {"ALL": "Все", "MEMBERSHIP_ENDED": "Членство закончилось", "MEMBERSHIP_CONTINUES": "Членство продолжается"}
    median_display = {}
    for state, row in lag_rows.items():
        low, high = row["median_lower_sessions"], row["median_upper_sessions"]
        median_display[state] = low if low == high else f"{low}-{high}"
    carry = "\n".join(
        f"| {label} | {lag_rows[state]['end_prices_missing']} | "
        f"{carry_rows[state, 1]['with_last_mark_no_older_than_limit']} | "
        f"{carry_rows[state, 5]['with_last_mark_no_older_than_limit']} | "
        f"{carry_rows[state, 10]['with_last_mark_no_older_than_limit']} | "
        f"{carry_rows[state, 10]['outside_limit']} | {displayed(lag_rows[state]['mean_lag_sessions_exact'])} | "
        f"{median_display[state]} |"
        for state, label in labels.items()
    )
    witnesses = " и ".join(
        " + ".join(f"{row['count']}×{row['age_sessions']}" for row in case["tail_sessions_and_counts"])
        for case in archive["median_witnesses"]
    )
    counts = archive["aggregate_control"]
    total = lag_rows["ALL"]
    return f"""# Шаг цены, исполнение и давность отметки

## Лимит до появления цены

Пакет фиксирует количество, лимит каждой заявки и резерв до открытия следующих цен. Для отметки M в центах допустимое неблагоприятное расстояние при 10 б.п. равно целой части M/1000. Лимит покупки M плюс это расстояние, лимит продажи M минус оно. Включение k-го тика начинается ровно при отметке 1000k центов. До 999 центов допускается только касание отметки или улучшение. На 1000 центах лимиты равны 1001 для покупки и 999 для продажи. На 2000 центах предел допускает два тика, с лимитами 2002 и 1998

За покупку резервируется q × L × 10 003 миллионных USD. Сначала резервируется A, затем B. При отказе пакет сохраняет поданные количества и исходный резерв. У отсутствующей цены поданной заявки статус UNKNOWN. При нулевой подаче цена этого выпуска не требуется. Исполнение по касанию считается по фактической учебной цене, комиссия равна 3c миллионных USD за акцию по цене c центов

## Сравнение на одной базе подач

Для каждой ленты и каждого лимита есть 1200 изолированных заявок. Это 300 месяцев, две бумаги и две стороны по одной акции. Неблагоприятное предложение определяется знаком s × (C-M), где s равно 1 для покупки и -1 для продажи. Отклонение в процентах равно 100 × s × (C-M)/M, в б.п. множитель 10 000. Среднее положительное отклонение включает все поданные заявки с известной ценой и принимает ноль при улучшении или касании. Так знаменатель остается одним и тем же у обоих лимитов

| Лента | Лимит | Подано | Неблагоприятная цена | Отказы | Доля отказов | Среднее неблагоприятное предложение на подачу, б.п. | Комиссия, миллионные USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
{comparison}

В MOVING процентный лимит дает {moving['limit_miss_count']} отказов, один цент дает {moving_cent['limit_miss_count']}. Относительный лимит в контроле FLAT дает {flat['limit_miss_count']} отказов. В MOVING меняются и число допустимых тиков, и целый ход предложенной цены после округления. Комиссия начисляется только на исполненное количество и составляет 3 б.п. от исполненного номинала

| Лента | Тиков при 10 б.п. | Общие подачи | Отказ только при 10 б.п. | Отказ только при одном центе | Разность отказов |
| --- | ---: | ---: | ---: | ---: | ---: |
{tick_breakdown}

При нуле допустимых тиков относительный предел строже на один цент. При одном тике пределы совпадают. При двух тиках относительный предел включает второй неблагоприятный тик. В MOVING относительный лимит дает {extra_misses} дополнительных отказов ниже 1000 центов и устраняет {avoided_misses} отказов от 2000 центов. Чистая разность равна {extra_misses - avoided_misses} отказам. Неблагоприятное предложение измеряется до фильтра исполнения

## Механическая оценка при пропущенном закрытии

Из {formatted_int(counts['h60'])} ключей H60 за 1997-2021 годы у {total['end_prices_missing']} отсутствует допустимая отметка конца месяца. Пропуски приходятся на {counts['missing_months']} месяцев. Перенос последней отметки измерен только как доля этих пропусков, для которых давность не превосходит заданный предел

| Членство | Пропуски | До 1 сессии | До 5 сессий | До 10 сессий | Свыше 10 | Средняя давность | Медиана по группам |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{carry}

Средняя давность равна сумме сессий, деленной на число пропусков. Для общей медианы обе центральные порядковые статистики относятся к группе свыше 10 сессий. Нижняя граница равна 11. Если k-е значение равно d, последние n-k+1 наблюдений имеют давность не меньше d. Поэтому для группы из n с нижней границей L и суммой S верхняя граница по сумме равна целой части (S-(k-1)L)/(n-k+1). Из сумм групп следует верхняя граница 19. Распределения хвоста {witnesses} сохраняют число и сумму сессий и дают обе границы по этой группировке

У {counts['no_later']} ключей после сигнала нет допустимой отметки в пределах месяца. Для них исходной остается цена сигнальной границы. У остальных {total['end_prices_missing'] - counts['no_later']} есть более поздняя отметка. В агрегатах не обнаружено пропусков до последней допустимой цены и смен кода источника у нее. При механической подстановке изменение цены за весь интервал давности принимается равным нулю. Выбытие из состава не устанавливает юридическое событие, а давность не дает объема, цены или факта исполнения. Данные не содержат состоявшихся позиций широкого счета. Для горизонтов 35, 40 и 50 лет распределение давности остается UNKNOWN. Рыночное исполнение UNKNOWN, широкий расчет STOP
"""


def run(root, out):
    trials, limits, tick_ranges = synthetic_outputs(root)
    groups = read_lag_groups(read_rows(root / R104 / "reference/lags.csv"))
    totals = reconcile_months(read_rows(root / R104 / "shared/gaps.csv"), groups)
    coverage, lag_summary, by_membership = lag_statistics(groups)
    manifest = R104 / "sol_4.sha256"
    summary = {
        "base_sha": BASE, "source_manifest": manifest.as_posix(),
        "source_manifest_sha256": hashlib.sha256((root / manifest).read_bytes()).hexdigest(),
        "python": "CPython 3.13",
        "wide_market_run": "STOP", "wide_market_status": "UNKNOWN", "market_execution_status": "UNKNOWN",
        "wide_market_account_years": 0,
        "synthetic": {
            "isolated_trials": len(trials), "all_submissions": [row for row in limits if row["series"] == "ALL"],
            "tick_ranges": tick_ranges,
        },
        "archive": {
            "aggregate_control": totals, "longer_horizons_lag_status": "UNKNOWN",
            "end_price_missing_fraction_exact": str(Fraction(totals["missing"], totals["h60"])),
            "coverage": coverage, "lag_summary": lag_summary, "median_witnesses": median_tail_examples(by_membership),
        },
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (
        ("execution_trials.csv", trials), ("execution_limits.csv", limits), ("tick_ranges.csv", tick_ranges),
        ("tick_thresholds.csv", tick_thresholds()), ("lag_coverage.csv", coverage), ("lag_summary.csv", lag_summary),
    ):
        csv_output(out, name, result)
    json_output(out, "contract_examples.json", contract_examples())
    json_output(out, "summary.json", summary)
    (out / "section.md").write_text(render_section(summary), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
