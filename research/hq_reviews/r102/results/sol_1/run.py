"""Публикация архивных пулов H12-H60, границ замен и раздела ВКР"""

import csv
import gzip
import io
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis_r102 import EARLY_END, VARIANTS, analyze, member_rows
from archive import REVISION, load, month_index, month_text
from joint_pool import LENGTHS, PRICE_WARMUP, SIZE


MONTH_FIELDS = (
    "month", "return_month", "rows", "p_count", "h12", "h24", "h36", "h60",
    "h60_one_source", "h60_cut2000", "h60_no_spell",
)
TABLES = {
    "months": MONTH_FIELDS,
    "earlier_months": MONTH_FIELDS,
    "windows": ("years", "required", "first_month", "last_month", "market_status"),
    "variants": ("years", "variant", "months", "first_signal"),
    "adjacent": ("first_month", "last_month", "decisions", "status"),
    "rolling12": ("first_month", "last_month", "decisions", "status"),
    "place_examples": ("example", "first_month", "last_month", "month", "place", "series", "spell", "persistent"),
    "first_signal_history": ("lookback", "from_month", "to_month"),
}
POOL_FIELDS = (
    "signal", "series", "spell", "p", "month", "scope", "known_months", "first_blocking_month",
    "first_blocking_reason", "history_status", "h12", "h24", "h36", "h60", "h60_no_spell",
    "h60_one_source", "h60_cut2000", "known_no_spell", "known_one_source", "reason_one_source", "known_cut2000",
)


VARIANT_LABELS = {
    "h12": "H12",
    "h24": "H24",
    "h36": "H36",
    "h60": "H60",
    "h60_one_source": "H60 с одним источником",
    "h60_cut2000": "H60 без предыстории до 2000",
    "h60_no_spell": "H60 без совпадения spell",
}


def table(path, rows, columns):
    if rows:
        columns = (*columns, *(field for field in rows[0] if field not in columns))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def compressed_pool(path, result, calendar):
    rows = member_rows(result["pools"], calendar, frozenset(result["dates25"]))
    with path.open("wb") as stream:
        with gzip.GzipFile(filename="", mode="wb", fileobj=stream, mtime=0) as zipped:
            with io.TextIOWrapper(zipped, encoding="utf-8", newline="") as text:
                writer = csv.DictWriter(text, fieldnames=POOL_FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)


def comparison_summary(rows):
    valid = [row for row in rows if row["status"] == "OK"]
    smallest = min(valid, key=lambda row: row["common_series_same_spell"], default=None)
    return dict(
        total=len(rows), statuses=dict(Counter(row["status"] for row in rows)),
        feasible=len(valid),
        positive_minimum=sum(row["min_changed_places"] > 0 for row in valid),
        smallest_feasible_intersection=smallest,
        largest_common=max((row["common_series_same_spell"] for row in rows
                            if row["common_series_same_spell"] is not None), default=None),
    )


def summarize(archive, result):
    early = [row for row in result["months"] if month_index(row["month"]) <= EARLY_END]
    counts = dict(
        decisions=len(result["months"]), dated_membership=sum(row["rows"] is not None for row in result["months"]),
        rows=sum(row["rows"] or 0 for row in result["months"]),
        total_projection_calendar=len(archive.dates),
        total_projection_membership_dates=len(archive.series),
        total_projection_series_keys=sum(map(len, archive.series.values())),
        total_projection_after_keys=sum(map(len, archive.after.values())),
        pool_output_rows=sum(pool.rows or 0 for pool in result["pools"]),
    )
    diffs = {
        field: dict(
            changed_dates=sum(row[field] > 0 for row in result["base_differences"]),
            changed_keys_over_dates=sum(row[field] for row in result["base_differences"]),
        )
        for field in ("keys_added_by_no_spell", "keys_lost_for_one_source", "keys_lost_by_cut2000")
    }
    return dict(
        revision=REVISION, input_sha256=archive.hashes, market="US", counts=counts,
        cutoffs=dict(history_end_lag=2, completed_month_rule="STRICTLY_BEFORE_CURRENT_SIGNAL_DATE",
                     width=SIZE, supported_lengths=LENGTHS, history_start_without_early="2000-01",
                     adjusted_close_warmup_sessions=PRICE_WARMUP),
        scope=dict(
            archive_identity="TECHNICAL_SERIES_AND_MEMBERSHIP_SPELL",
            stable_issue="UNKNOWN", historical_version_availability="UNKNOWN",
            market_result="UNKNOWN", actual_turnover_and_execution="UNKNOWN",
            market_run="STOP", market_months_run_in_r102=0, market_years_run_in_r102=0,
        ),
        first_signal=result["months"][0], first_signal_history=result["first_signal_history"],
        early_projection=dict(
            first_month=early[0]["month"], last_month=early[-1]["month"], months=len(early),
            observed_months=sum(row["rows"] is not None for row in early),
            rows=sum(row["rows"] or 0 for row in early), p_keys=sum(row["p_count"] or 0 for row in early),
            widths_from_16={name: sum((row[name] or 0) >= SIZE for row in early) for name in VARIANTS},
        ),
        windows=result["windows"], horizon_details=result["horizon_details"],
        mask_differences=diffs, prefix_checks=result["prefix_checks"],
        adjacent=comparison_summary(result["adjacent"]), rolling12=comparison_summary(result["rolling12"]),
    )


def formatted(number):
    return f"{number:,}".replace(",", " ") if number is not None else "-"


def chapter(result, info):
    variant_rows = [
        "| Условие | Первый достаточный сигнал | Сигналы от 16 | Длиннейший отрезок, мес. | Полные календарные годы |",
        "| :--- | :--- | ---: | ---: | ---: |",
    ]
    baseline = {row["variant"]: row for row in result["variants"] if row["years"] == 25}
    for key, label in VARIANT_LABELS.items():
        row = baseline[key]
        variant_rows.append(
            f'| {label} | {row["first_signal"] or "-"} | {row["months"]}'
            f' | {row["longest_months"]} | {row["full_calendar_years"]} |'
        )
    horizon_rows = [
        "| Цель, лет | Нужно решений | Есть календарь | Есть датированный состав | H60 от 16 | Рыночных лет в R102 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in result["windows"]:
        horizon_rows.append(
            f'| {row["years"]} | {row["required"]} | {row["calendar_months"]}'
            f' | {row["dated_membership_months"]} | {row["h60"]} | {row["market_years_run_in_r102"]} |'
        )
    a = info["first_signal"]
    need = info["first_signal_history"][-1]
    early = info["early_projection"]
    effect = info["mask_differences"]
    adjacent, rolling = info["adjacent"], info["rolling12"]
    adj_example, roll_example = adjacent["smallest_feasible_intersection"], rolling["smallest_feasible_intersection"]
    if adj_example and roll_example:
        place_example = (
            f'Среди {adjacent["feasible"]} допустимых пар наименьшее пересечение равно '
            f'{adj_example["common_series_same_spell"]} серий одного spell, '
            f'между {adj_example["first_month"]} и {adj_example["last_month"]}. '
            f'Среди {rolling["feasible"]} допустимых окон из 12 решений минимум равен '
            f'{roll_example["common_series_same_spell"]} с {roll_example["first_month"]}'
            f' по {roll_example["last_month"]}. Положительная нижняя граница получена у '
            f'{adjacent["positive_minimum"]} пар и {rolling["positive_minimum"]} окон. '
            'Достигающие наборы из 16 ключей сохранены по каждому сигналу двух примеров'
        )
    else:
        place_example = "Наблюдаемые пересечения и статусы применимости сохранены для всех пар и окон"

    return f"""# Совместная история по архивным обозначениям США

## Пул на дате решения

Условие P требует непрерывных пар закрытий на 253 сессиях и отсутствия отмеченного конфликта на сигнале. Для H с длиной L нужен текущий P и исторические P той же серии и того же периода членства spell во всех L месяцах от t−L−1 до t−2. По каждому прежнему ключу должны быть скорректированное закрытие и продолжение того же периода членства на конце следующего месяца. Этот конец должен строго предшествовать текущей сессии. Перед чтением флагов конца проверяется дата. Текущий состав определяется только по проекции признаков до проверки исходов. [Пулы и первые пропуски](pool.csv.gz)

Ключ серии соответствует буквальному архивному обозначению. Период spell отделяет повторные входы. Тождество выпуска и класса, фактическое время появления архивных версий и право на торговлю остаются UNKNOWN. Временная проверка действует внутри фиксированной проекции. Удаление последующих снимков и исходов подтверждено на трех срезах. [Проверки отсечек](summary.json)

## Что дает ранний архив

Январю 1997 соответствует сигнал {a["month"]}. У него {a["rows"]} строк состава и {a["p_count"]} ключей P. Для H60 нужна история с {need["from_month"]} по {need["to_month"]}. По календарю охвачены все {need["archive_calendar_months"]} месяцев. Датированный состав есть в {need["dated_membership_months"]}, отсутствует в {need["membership_months_missing"]}. Максимальный подтвержденный непрерывный отрезок перед отсечкой составляет {need["max_supported_suffix"]} месяцев. На старте H60 пуст в этой проекции. [Предыстория первого сигнала](first_signal_history.csv)

Из {early["months"]} ранних дат с {early["first_month"]} по {early["last_month"]} датированный состав есть у {early["observed_months"]}. В них {formatted(early["rows"])} строк и {formatted(early["p_keys"])} ключей P. Ширину от 16 подтверждают {early["widths_from_16"]["h12"]} ранних дат для H12, {early["widths_from_16"]["h24"]} для H24, {early["widths_from_16"]["h36"]} для H36 и {early["widths_from_16"]["h60"]} для H60. Ранние месяцы затем входят в предысторию более поздних H60. [Помесячные результаты](months.csv)

{chr(10).join(variant_rows)}

Запрет на предысторию до января 2000 исключает {baseline["h60"]["months"]-baseline["h60_cut2000"]["months"]} подтвержденных решений H60 и сдвигает первый достаточный сигнал с {baseline["h60"]["first_signal"]} на {baseline["h60_cut2000"]["first_signal"]}. Снятие совпадения spell при сохранении прежнего ключа серии и проверки member_end меняет состав H60 на {effect["keys_added_by_no_spell"]["changed_dates"]} датах. В принципе повторное включение может сменить spell между концом прежней истории и сигналом, поэтому это равенство относится к выданным данным. Дополнительное требование sources253=1 у текущего и исторических признаков и same_source_end=1 на прежних концах меняет ширину на {effect["keys_lost_for_one_source"]["changed_dates"]} датах. Число сигналов шириной от 16 уменьшается на {baseline["h60"]["months"]-baseline["h60_one_source"]["months"]}, первый достаточный месяц сдвигается на {baseline["h60_one_source"]["first_signal"]}. [Развертка горизонтов и вариантов](variants.csv)

## Сколько мест приходится менять

Для группы соседних решений обозначим C мощность пересечения пулов по паре (series, spell). Когда каждый пул содержит хотя бы 16 ключей, максимальное число мест с одной и той же серией и spell на всех датах равно min(16,C). Нижняя граница меняющихся мест равна max(0,16−C). Для пары дат это минимум замен, для 12 решений это минимум разных мест, которые не сохранялись весь период. Граница достигается, если общие ключи закрепить на одних местах, а остальные места заполнить доступными ключами отдельно по датам. Например, при 15 общих ключах и разных дополнительных ключах достаточно одного меняющегося места даже при нескольких заменах на нем

{place_example}. Пересечения рассчитаны ретроспективно. Фактический выбор на сигнале, сделки, денежный оборот и прекращение торгов из них не следуют. [Пары](adjacent.csv) [Окна по 12 решений](rolling12.csv) [Достигающие примеры](place_examples.csv)

## Что остается до длинного опыта

{chr(10).join(horizon_rows)}

Колонки разделяют календарь, опубликованный состав, входы H60 и завершенный счет. Для 35, 40 и 50 лет в составе учтены еще 11 решений января-ноября 1996. Ось решений заканчивается ноябрьским сигналом 2021, декабрь служит последним месяцем управления. Для минимальной цели остается подтвердить H60 еще на {result["windows"][0]["required"]-result["windows"][0]["h60"]} датах решений, а сопоставление технических ключей с выпуском требует отдельного свидетельства. Нужны данные предыстории, включая прогрев P до начала каждой истории. Рыночный расчет STOP, непрерывные рыночные результаты UNKNOWN. [Все четыре горизонта](windows.csv)
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    try:
        archive = load(repo)
    except ValueError as error:
        (out / "summary.json").write_text(
            json.dumps(dict(revision=REVISION, status="STOP", reason=str(error)), ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        raise
    result = analyze(archive)
    content = summarize(archive, result)
    manuscript = chapter(result, content)
    for name, columns in TABLES.items():
        table(out / f"{name}.csv", result[name], columns)
    compressed_pool(out / "pool.csv.gz", result, archive.dates)
    (out / "summary.json").write_text(
        json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
