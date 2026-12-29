"""Публикация диагностических пулов Марковица и раздела ВКР"""

import csv
import json
import sys
from collections import Counter
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from analysis_r101 import analyze
from archive import REVISION, load, month_text
from joint_pool import EQUITY_TARGET, ISSUES, ISSUE_CAP, LOOKBACKS, MIN_EQUITY_ISSUES, PRICE_WARMUP_SESSIONS, rank_cap


TABLES = {
    "pool": ("signal_date", "security_id", "month", "known_months", "first_missing_month", "first_missing_reason"),
    "months": ("month", "return_month", "signal_date", "signal_at_utc", "status"),
    "windows": ("years", "required", "first_month", "last_month", "market_status",
                "joint12", "joint24", "joint36", "joint60"),
    "transitions": ("previous_month", "month", "lookback", "status"),
}


def csv_out(path, rows, columns):
    if rows:
        columns = (*columns, *(field for field in rows[0] if field not in columns))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def summarize(archive, result):
    months, pool = result["months"], result["pool"]
    decision_axis = {cal.month for cal in archive.calendar}
    outside = [
        dict(month=month_text(month), signal_date=archive.cohorts[month].signal_date.isoformat(), keys=len(keys))
        for month, keys in sorted(archive.features.items()) if month not in decision_axis
    ]
    width = {}
    for lookback in LOOKBACKS:
        count = Counter(
            "NO_SOURCE" if row[f"joint{lookback}"] is None
            else "16_OR_MORE" if row[f"joint{lookback}"] >= ISSUES
            else "8_TO_15" if row[f"joint{lookback}"] >= MIN_EQUITY_ISSUES
            else "0_TO_7"
            for row in months
        )
        width[lookback] = dict(
            width_bands=dict(count), rank_cap_for_16=rank_cap(lookback),
            max_confirmed_joint=max((r[f"joint{lookback}"] for r in months if r[f"joint{lookback}"] is not None),
                                    default=None),
        )

    return dict(
        revision=REVISION, input_sha256=archive.hashes, market="US",
        scope=dict(
            design_calendar_months=len(months), dated_input_months=sum(row["dated_keys"] is not None for row in months),
            eligible_months_are_model_inputs_only=True,
            market_months_run_in_r101=0, market_years_run_in_r101=0, new_optimizations_in_r101=0,
            market_run="STOP", continuous_market_result="UNKNOWN",
            actual_covariance_rank="UNKNOWN", actual_turnover_and_delisting="UNKNOWN",
            broad_market_universe_coverage="UNKNOWN", original_version_publication_time="UNKNOWN",
        ),
        cutoff_rule=dict(
            history_end_lag_months=2, availability="STRICTLY_BEFORE_SIGNAL_UTC",
            historical_feature="SAME_SECURITY_PRICE7", lookbacks_months=LOOKBACKS,
            price_warmup_sessions=PRICE_WARMUP_SESSIONS,
        ),
        parameters=dict(width=ISSUES, issue_cap=ISSUE_CAP, equity_target=EQUITY_TARGET),
        counts=dict(
            input_cohort_dates=len(archive.cohorts), input_feature_keys=sum(map(len, archive.features.values())),
            input_feedback_keys=sum(map(len, archive.labels.values())), projected_current_candidates=len(pool),
            no_usable_current_months=sum(row["status"] == "UNKNOWN" for row in months),
            feedback_status_counts=archive.label_statuses,
            first_gap_under_60=dict(Counter(row["first_missing_reason"] for row in pool
                                            if row["first_missing_reason"] is not None)),
        ),
        input_dates_outside_decision_axis=outside, widths=width, windows=result["windows"],
        window_stats=result["window_stats"], transitions=result["transition_stats"],
        isolation_on_archived_prefixes=result["prefix_witnesses"],
    )


def chapter(result, summary):
    horizon_table = [
        "| Цель, лет | Нужно сигналов | Даты с ключами S03 | Без датированного слоя | Пул 12 / 24 / 36 / 60 | Нужна история для 60 с |",
        "| ---: | ---: | ---: | ---: | :---: | :--- |",
    ]
    for row in result["windows"]:
        counts = " / ".join(str(row[f"joint{size}"]) for size in LOOKBACKS)
        horizon_table.append(
            f'| {row["years"]} | {row["required"]} | {row["dated_months"]} | {row["months_without_dated_layer"]}'
            f' | {counts} | {row["history_first_for_start60"]} |'
        )
    first_window = result["window_stats"][0]
    width_table = [
        "| История, мес. | Сигналы с 16+ | Первый сигнал | Самый длинный отрезок, мес. | Полные календарные годы по месяцу управления | Предел ранга при 16 | Даты с 8-15 выпусками |",
        "| ---: | ---: | :--- | ---: | ---: | ---: | ---: |",
    ]
    for size in LOOKBACKS:
        row = first_window["joint"][size]
        width = summary["widths"][size]["width_bands"]
        width_table.append(
            f'| {size} | {row["months"]} | {row["first"] or "-"} | {row["longest_months"]}'
            f' | {len(row["complete_return_years"])} | {rank_cap(size)} | {width.get("8_TO_15", 0)} |'
        )
    widest_history = first_window["joint"][60]
    baseline = first_window["dated"]
    medium = first_window["joint"][36]
    ready_years = widest_history["complete_return_years"]
    ready_period = f", первый {ready_years[0]} и последний {ready_years[-1]}" if ready_years else ""
    first_gap = summary["counts"]["first_gap_under_60"]
    gap_candidates = f"{sum(first_gap.values()):,}".replace(",", " ")
    missing_key_count = f'{first_gap.get("HISTORICAL_KEY_ABSENT", 0):,}'.replace(",", " ")
    earliest_window = result["windows"][0]
    decision_examples = result["transition_stats"][12]["future_snapshot_examples"]
    bound12 = result["transition_stats"][12]
    bound60 = result["transition_stats"][60]
    example = decision_examples[0] if decision_examples else None
    if example is not None and example["both_width16"]:
        false_filter = (
            f'В окне 12 месяцев {example["previous_month"]} дает {example["prev_joint"]} выпусков, '
            f'а {example["month"]} дает {example["joint"]}. В пересечении {example["overlap"]}, '
            f'поэтому при двух наборах по 16 неизбежны как минимум {example["minimum_replacements"]} замены. '
            f'Фильтрация первого сигнала по наличию выпуска в следующем опубликованном снимке '
            f'оставила бы {example["retained_if_future_snapshot"]} выпусков и ошибочно сняла бы этот сигнал'
        )
    else:
        false_filter = "Признаки следующего снимка используются только для ретроспективной диагностики состава"

    return f"""# Совместная история для портфеля Марковица на рынке США

## Какие данные доступны на сигнале

Пул строится из выпусков с price7 на самом сигнале t. Для окна длины L один и тот же выпуск должен иметь ключ с price7 в каждом месяце от t−L−1 до t−2 включительно. У каждого из этих ключей требуется завершенная месячная метка допустимого архивного статуса, ставшая доступной строго раньше отсечки сигнала в UTC. Метки текущего и предыдущего сигнальных месяцев не участвуют. Обратный проход от t−2 показывает длину непрерывного отрезка и первый встретившийся пробел. Удаление недоступных к отсечке меток и будущих снимков проверено на трех датах проекции. Это проверка по выданным временам доступности. Время публикации исходных редакций остается UNKNOWN. [Ключи и пробелы](pool.csv) [Хеши отсечек](summary.json)

Даже наличие 16 строк в каждом месяце не гарантирует 16 общих выпусков. Например, если первые шесть месяцев содержат только 16 выпусков A, следующие шесть только 16 других выпусков B, а на сигнале видны обе группы, пересечение всех 12 месяцев пусто. Склеивание строк разных выпусков подменило бы выровненную матрицу

## Ширина, ранг и вложение

Пусть X содержит L совместных месячных наблюдений, по одному столбцу на каждый из 16 выпусков. После центрирования Xc сумма по каждому столбцу равна нулю, поэтому

$$
\\operatorname{{rank}}(\\widehat{{\\Sigma}})=\\operatorname{{rank}}(X_c^\\mathsf{{T}}X_c)
=\\operatorname{{rank}}(X_c)\\leq \\min(16,L-1)
$$

При L=12 ранг для 16 выпусков ограничен числом 11. При 24, 36 и 60 наблюдениях размер допускает полный ранг, а его фактическое значение UNKNOWN. В полном архиве роли есть флаги пригодности и сроки, величины доходностей в проекцию не входят

При N подтвержденных выпусках и лимите 10% на один выпуск максимальная доля вложений без заемных средств равна min(1,N/10). Для ровно 80% необходимо как минимум восемь выпусков, причем при восьми все получают по 10%. Такой вектор достижим в непрерывной весовой модели. С 8-15 выпусками геометрия допускает 80%, а модель требует 16 выпусков. При N<8 доступная доля ниже 80%. Если 80% задает верхнюю границу, деньги заполняют остаток, включая случай без акций. Это ограничения на веса до учета цен отдельных лотов и счета

{chr(10).join(width_table)}

При истории 36 месяцев найдено {medium["runs"]} непрерывных отрезка. Из {medium["months"]} пригодных сигналов {medium["longest_months"]} попадают в самый длинный отрезок. [Помесячная ширина и ограничения](months.csv)

## Сколько истории доступно для длинного опыта

{chr(10).join(horizon_table)}

У {baseline["months"]} дат решений есть опубликованный слой S03, что покрывает {len(baseline["complete_return_years"])} полный календарный год по месяцу управления. Для 60-месячного окна совместный пул от 16 доступен {widest_history["longest_months"]} месяцев подряд с {widest_history["longest_first"] or "-"} по {widest_history["longest_last"] or "-"}. Это {len(ready_years)} полных календарных лет пригодных входов{ready_period}. Для минимальной цели остается подтвердить ширину еще на {earliest_window["required"]-widest_history["months"]} сигналах. Для ее первого сигнала нужна история по выпускам начиная с {earliest_window["history_first_for_start60"]}, а перед первым историческим примером требуется {PRICE_WARMUP_SESSIONS} торговые сессии ценового прогрева

У {gap_candidates} ключей нынешних сигналов история короче 60 месяцев. У {missing_key_count} из них первый при обратном проходе пробел связан с отсутствием конкретного выпуска в прежнем снимке. Для дальнейшего расширения нужен датированный ряд ключей выпусков, позволяющий связать наблюдения одной бумаги через месяцы. [Первые пробелы](pool.csv)

Последний сигнал на оси относится к ноябрю 2021, его месяц управления декабрь. Отдельный опубликованный слой признаков за декабрь 2021 относится к диагностике конечной даты, решение на январь 2022 вне окна. Рыночный расчет этого этапа STOP, пройденных рыночных лет в R101 ноль. Полные календарные годы в таблице относятся к пригодности входов одного компонента. Реальная ширина всего рынка, прохождение счета и годовые результаты остаются UNKNOWN. [Четыре окна и непрерывность](windows.csv)

## Замены между соседними сигналами

При двух пулах P и Q шириной от 16 максимальное сохранение в составе из 16 равно min(16,|P∩Q|). Для достижения этой границы сначала берутся общие выпуски, затем недостающие добираются в каждом пуле отдельно. Нижняя граница числа замен равна max(0,16−|P∩Q|). При меньшей ширине одной из дат два состава по 16 задать нельзя

{false_filter}. По 12-месячному окну положительная нижняя граница получена в {bound12["switches_with_forced_replacements"]} переходах. Для 60-месячного окна на всех {bound60["both_width16"]} переходах с достаточной шириной нижняя граница равна нулю. Значения относятся к выбору ключей, оборот в деньгах зависит от позиций и операций. Отсутствие выпуска в следующем снимке требует проверки причины и не подтверждает прекращение торгов. [Пересечения, замены и диагностика будущего фильтра](transitions.csv)
"""


def run(repo, out):
    archive = load(repo)
    result = analyze(archive)
    summary = summarize(archive, result)
    manuscript = chapter(result, summary)
    out.mkdir(parents=True, exist_ok=True)
    for name, fields in TABLES.items():
        csv_out(out / f"{name}.csv", result[name], fields)
    (out / "summary.json").write_text(
        json.dumps(summary, default=json_number, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
