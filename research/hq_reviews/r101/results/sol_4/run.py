"""Повтор Sol 4 в R101, только статический расчет по проекциям."""

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from coverage import (
    LAST_SIGNAL, LOOKBACKS, TERMINAL_MONTH, THRESHOLDS, YEARS,
    audit_paths, complete_calendar_years, dated_analysis, dated_thresholds, early_analysis,
    longest_month_span, signal_groups, validate_timeline,
)
from supplier import specification
from universe import registry_examples

R101 = Path("research/hq_reviews/r101")
BASE_SHA = "2ec9bf49070d267c1ad6178c09c402a0d7a87e31"


def read_rows(root, name):
    with (root / R101 / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(out, name, document):
    (out / name).write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def total(rows, field):
    return sum(row[field] for row in rows if row[field] is not None)


def assemble_months(timeline, early, dated):
    early_months = {}
    for row in early:
        detail = early_months.setdefault(
            row["month"], {"early_date": row["date"], "early_archive_members": row["archive_members"]}
        )
        sessions = row["sessions"]
        detail[f"early_closes{sessions}"] = row["closes"]
        detail[f"early_bars{sessions}"] = row["bars"]
    axis = {row["month"] for row in timeline}
    if not early_months.keys() <= axis or not dated.keys() <= axis | {TERMINAL_MONTH}:
        raise ValueError("вход за пределами календаря")
    if early_months.keys() & dated.keys():
        raise ValueError("пересечение ранних агрегатов и выпусков S03")
    early_blank = dict.fromkeys(next(iter(early_months.values())))
    dated_blank = dict.fromkeys(next(iter(dated.values())))
    output = []
    for row in timeline:
        month = row["month"]
        first = early_months.get(month)
        keys = dated.get(month)
        evidence = "S03_KEYS" if keys is not None else "EARLY_AGGREGATES" if first is not None else "NO_SOURCE"
        output.append({
            **row, "evidence": evidence,
            "market_denominator_status": "UNKNOWN",
            "wide_usable_input_status": "UNKNOWN",
            **(first if first is not None else early_blank),
            **(keys if keys is not None else dated_blank),
        })
    return output


def time_coverage(rows):
    return {
        "months": len(rows),
        "longest_decision_span": longest_month_span(row["month"] for row in rows),
        "full_return_years": complete_calendar_years(row["return_month"] for row in rows),
    }


def window_analysis(months):
    windows = []
    profiles = {}
    for years in YEARS:
        sample = [row for row in months if row[f"y{years}"] == "1"]
        dated = [row for row in sample if row["evidence"] == "S03_KEYS"]
        early = [row for row in sample if row["evidence"] == "EARLY_AGGREGATES"]
        quotes = [row for row in dated if row["conditional_quotes"] > 0]
        windows.append({
            "years": years, "required": len(sample), "first_month": sample[0]["month"],
            "last_month": sample[-1]["month"], "market_status": "UNKNOWN",
            "signal_months": len(dated), "early_months": len(early),
            "missing_months": len(sample) - len(dated) - len(early),
            "signal_rows": total(dated, "signal_rows"),
            "conditional_quotes": total(dated, "conditional_quotes"),
        })
        profiles[str(years)] = {
            "raw_evidence": time_coverage([row for row in sample if row["evidence"] != "NO_SOURCE"]),
            "early_aggregate_evidence": time_coverage(early),
            "dated_s03_keys": time_coverage(dated),
            "positive_conditional_quote_count": time_coverage(quotes),
            "wide_market_ready_years_proven": 0,
            "wide_market_accounts_completed_in_r101": 0,
            "wide_market_accounts_independently_validated_in_r101": 0,
        }
    return windows, profiles


def early_profile(bounds):
    profiles = {}
    for sessions in LOOKBACKS:
        rows = [row for row in bounds if row["sessions"] == sessions]
        ranges = {}
        for field in ("archive_members", "closes", "bars", "close_minus_bars", "intersection_lo",
                      "intersection_hi", "union_lo", "union_hi", "close_only_lo", "close_only_hi",
                      "unlinked_close_only_hi", "unlinked_union_hi"):
            values = [row[field] for row in rows]
            ranges[field] = [min(values), max(values)]
        counts = {}
        for field in ("closes", "bars", "intersection", "union", "unlinked_intersection", "unlinked_union"):
            counts[field] = {}
            for threshold in THRESHOLDS:
                seen = Counter(row[f"{field}_threshold_{threshold}"] for row in rows)
                counts[field][threshold] = {
                    status: seen[status] for status in ("GUARANTEED", "POSSIBLE", "BELOW", "UNKNOWN")
                }
        profiles[str(sessions)] = {"months": len(rows), "min_max": ranges, "threshold_counts": counts}
    return profiles


def future_diagnostic(dated, path_rows):
    thresholds = dated_thresholds(dated)
    totals = {
        field: total(dated, field)
        for field in ("signal_rows", "original_admitted", "quarantined_admissions", "additional_round2",
                      "additional_round3", "observed_s04_keys", "missing_s04_keys", "conditional_quotes",
                      "dropped_by_following_close_filter", "s04_without_conditional_quote",
                      "quote_with_unresolved_entry_event", "quote_with_quarantine",
                      "entry_event_no_record", "entry_event_cash_supported", "entry_event_split_document",
                      "entry_event_unresolved", "entry_event_unknown")
    }
    by_year = []
    for year in sorted({row["month"][:4] for row in dated}):
        rows = [row for row in dated if row["month"].startswith(year)]
        by_year.append({
            "signal_year": year, "dated_months": len(rows),
            "signal_rows": total(rows, "signal_rows"),
            "observed_s04_keys": total(rows, "observed_s04_keys"),
            "conditional_quotes": total(rows, "conditional_quotes"),
            "dropped_by_following_close_filter": total(rows, "dropped_by_following_close_filter"),
        })
    decision = [row for row in path_rows if row["in_decision_axis"]]
    return by_year, {
        "totals_on_decision_axis": totals,
        "thresholds_by_month": thresholds,
        "s04_observed_date_count": sum(row["observed_s04_keys"] > 0 for row in dated),
        "absent_s04_on_dates_with_some_s04": sum(
            row["missing_s04_keys"] for row in dated if row["observed_s04_keys"]
        ),
        "s03_on_dates_without_s04": sum(row["signal_rows"] for row in dated if not row["observed_s04_keys"]),
        "entry_event_status_counts": dict(sorted(Counter(
            row["entry_event_status"] or "UNKNOWN" for row in decision if row["s04_present"]
        ).items())),
        "quote_status_counts": dict(sorted(Counter(
            row["quote_status"] or "UNKNOWN" for row in decision if row["s04_present"]
        ).items())),
    }


def registry_table(snapshots):
    return [
        {
            "case": case, "signal_date": snap["signal_date"], "cutoff_at_utc": snap["cutoff_at_utc"],
            "known_issues": snap["known_issues"], "known_issuers": snap["known_issuers"],
            "known_capitalizations": snap["known_capitalizations"],
            **snap["known_by_exchange"],
            "issue_aliases": "|".join(f"{row['security_id']}={row['ticker']}" for row in snap["members"]),
            "market_denominator_status": snap["market_denominator_status"],
        }
        for case, snap in snapshots
    ]


def interval_text(value):
    return f"{value[0]}-{value[1]}" if value[0] != value[1] else str(value[0])


def render_section(summary, early_bounds, windows):
    early = summary["early_37"]["253"]
    ranges = early["min_max"]
    diagnostic = summary["future_diagnostic"]
    counts = diagnostic["totals_on_decision_axis"]
    thresholds = diagnostic["thresholds_by_month"]
    baseline, removed = counts["signal_rows"], counts["dropped_by_following_close_filter"]
    january = summary["registry_survivorship"]
    example = next(row for row in early_bounds if row["month"] == "1996-12" and row["sessions"] == 253)
    n, c, b = (example[field] for field in ("archive_members", "closes", "bars"))
    i_lo, i_hi = example["intersection_lo"], example["intersection_hi"]
    endpoint_parts = " и ".join(
        f"({i}, {c - i}, {b - i}, {n - c - b + i})" for i in (i_lo, i_hi)
    )
    table = "\n".join(
        f"| {w['years']} | {w['required']} | {w['signal_months']} | {w['early_months']} | "
        f"{w['missing_months']} | {w['signal_rows']} | {w['conditional_quotes']} |"
        for w in windows
    )
    early_table = "\n".join(
        f"| {sessions} | {interval_text(profile['min_max']['closes'])} | "
        f"{interval_text(profile['min_max']['bars'])} | "
        f"{profile['threshold_counts']['closes']['200']['GUARANTEED']} | "
        f"{profile['threshold_counts']['bars']['200']['GUARANTEED']} | "
        f"{profile['threshold_counts']['intersection']['200']['GUARANTEED']} |"
        for sessions, profile in summary["early_120"].items()
    )
    survival_loss = 100 * len(january["incorrectly_removed"]) / len(january["initial_issues"])
    return f"""# Покрытие длинной истории и отбор по доступным данным

Единица проверки - выпуск на сигнале. Для 1997-2021 нужно 300 последовательных решений и оценка остатков на последнем закрытии декабря 2021 года. Сводные ранние месяцы описывают наличие рядов, ключи S03 - состав технического выпуска признаков, S04 - условные цены и статусы после сигнала. Знаменатель широкого рынка и пригодность входов для непрерывного расчета остаются UNKNOWN. В R101 пройдено 0 лет широкого счета. Сохраненный контроль до 30.12.2020 относится к ограниченному прежнему опыту

| Горизонт, лет | Решения | Месяцы с S03 | Только ранние сводки | Без таблиц | Ключи S03 | Условные закрытия после сигнала |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{table}

В 25-летнем окне сырье есть для всех 300 месяцев. Непрерывный участок с ключами S03 начинается в январе 2000 года и покрывает ключами все месяцы 21 календарного года по шкале месяцев оценки, с 2001 по 2021. Условные закрытия встречаются на 137 датах сигналов с июля 2010 года. Для 11 полных календарных лет на каждый сигнал приходится хотя бы одна такая цена следующей сессии. Полнота по счету требует также позиции, остатков, цен, прав и денежных расчетов

## Переход от свечей к закрытиям

Пусть в одном архивном составе N выпусков, из них C имеют полный ряд закрытий, B - свечи на той же длине. Для числа выпусков I в пересечении точны границы от max(0, C+B-N) до min(C, B). Объединение равно C+B-I. Снятие требования свечей с совместной маски добавляет C-I выпусков. Замена маски свечей маской закрытий меняет ее мощность на C-B при возможном выбытии B-I выпусков

На декабрьском сигнале 1996 года при 253 сессиях N={n}, C={c}, B={b}. Пересечение лежит в [{i_lo}, {i_hi}], объединение в [{example['union_lo']}, {example['union_hi']}], добавление к совместной маске в [{example['close_only_lo']}, {example['close_only_hi']}]. Обе границы дают допустимые размеры групп «оба ряда, только закрытия, только свечи, ни одного» равны {endpoint_parts}. Любое промежуточное целое I дает четыре неотрицательных размера с суммой N. Без доказанного общего состава из одних мощностей следует диапазон пересечения [0, {i_hi}], верхняя граница объединения становится {c + b}, а доля 95% общей совокупности неизвестна

На 37 ранних сигналах окна при 253 сессиях счетчик закрытий лежит в диапазоне {interval_text(ranges['closes'])}, свечей - {interval_text(ranges['bars'])}. Условно на общем составе закрытия достигают 400 и 95% на всех {early['threshold_counts']['closes']['400']['GUARANTEED']} из 37 дат. Свечи дают 200 на всех {early['threshold_counts']['bars']['200']['GUARANTEED']} датах, 400 - ни на одной. Счетчики не раскрывают выпуск, торговую площадку, непрерывную историю одного выпуска или долю рынка США

Даже если получить ключи и цены для всех 37 ранних месяцев, при неизменном выпуске S03 ширина от 200 достигалась бы максимум на {summary['frozen_s03_y25_months_ge200_upper']} из 300 дат. Поэтому для порога 200 нужно расширить еще {300 - summary['frozen_s03_y25_months_ge200_upper']} дат после 1999 года, где текущий S03 до порога не доходит

При общем составе 400 выпусков и 95% архивного знаменателя на всех 120 ранних датах достигают маска закрытий и объединение. Для порога 200 чувствительность к длине ряда видна сразу

| Сессии | Закрытия, выпусков | Свечи, выпусков | Даты с 200 закрытиями | Даты с 200 свечами | Даты с гарантией 200 в пересечении |
| ---: | ---: | ---: | ---: | ---: | ---: |
{early_table}

## Отбор по цене следующей сессии

На 263 датах исходное ядро S03 после карантина содержит {baseline} ключей раскрытия. Отбор по условной цене закрытия на следующей сессии оставляет {counts['conditional_quotes']} и исключает {removed} ({100 * removed / baseline:.2f}%). Из них {diagnostic['s03_on_dates_without_s04']} приходятся на месяцы без записей S04, еще {diagnostic['absent_s04_on_dates_with_some_s04']} - на отсутствующие записи в месяцах с S04, {counts['s04_without_conditional_quote']} имеют S04 без такой цены. Для порогов 16, 200 и 400 число дат меняется с {thresholds['16']['s03_before']}, {thresholds['200']['s03_before']}, {thresholds['400']['s03_before']} до {thresholds['16']['after_future_filter']}, {thresholds['200']['after_future_filter']}, {thresholds['400']['after_future_filter']}. В исходном техническом выпуске {counts['original_admitted']} ключей, карантин снимает {counts['quarantined_admissions']}. В двух дополнениях еще {counts['additional_round2']} и {counts['additional_round3']} записей вне ядра. Срез декабря 2004 года содержит 192 ключа из 502 позиций раскрытия E*TRADE. Остальные знаменатели дат относятся к раскрытиям SPY

Даже среди условных закрытий остаются {counts['quote_with_unresolved_entry_event']} ключей с нерешенным событием на входе. У {counts['entry_event_no_record']} ключей S04 стоит статус отсутствия записи о событии с неизвестной полнотой. Условная отметка поставщика характеризует цену в модели. Для доказательства сделки закрытия нужны запись биржи, условие, объем, время и поправки. Для подтверждения исполнения собственной заявки требуется связанное свидетельство. Условные цены не определяют глубину стакана и фактическую доходность

## Состав по времени доступности

Из версий с доступностью строго до сигнала выбирается последняя версия каждого эффективного интервала. История связывается по стабильному ключу выпуска, тикер атрибутируется на дату. В учебной ленте январский состав содержит {len(january['initial_issues'])} выпуска. Отбор по дожитию до конца марта оставляет {len(january['survivor_filtered_initial_issues'])} и ошибочно убирает {len(january['incorrectly_removed'])} ({survival_loss:.1f}%). Перенос всего мартовского состава в январь дополнительно подставил бы {len(january['incorrectly_backfilled_if_using_final_list'])} еще не наблюдавшихся выпуска. Удаление и подмена будущих версий сохраняют состав на старой отсечке. Это проверка причинности модуля на вымышленном источнике. Достаточность архива для настоящей исторической выборки остается UNKNOWN

Для стартового сигнала 1996-12 учебный календарь поставки начинается с 1991-11, заканчивается 1996-10 и требует 253 предшествующих торговых сессий к первому месяцу обучения. Точная первая сессия зависит от поставленного календаря. Для четырех горизонтов периоды и поля заданы в supplier_spec.json. Длинный рыночный расчет остается STOP до появления датированного полного реестра, связей ранних цен с выпусками, свидетельств по событиям и отдельного допуска
"""


def run(root, out):
    timeline = validate_timeline(read_rows(root, "shared/timeline.csv"))
    releases = read_rows(root, "reference/cohorts.csv")
    signal_index, grouped = signal_groups(read_rows(root, "shared/signals.csv"), releases)
    path_rows = audit_paths(signal_index, read_rows(root, "shared/paths.csv"))
    dated = dated_analysis(grouped, releases, path_rows)
    early_bounds = early_analysis(read_rows(root, "shared/early.csv"))
    months = assemble_months(timeline, early_bounds, dated)
    windows, profiles = window_analysis(months)
    yearly, diagnostic = future_diagnostic(
        [row for row in months if row["evidence"] == "S03_KEYS"], path_rows
    )
    snapshots, survivorship = registry_examples()
    early_37 = early_profile([row for row in early_bounds if row["in_y25"]])
    summary = {
        "input_sha": BASE_SHA,
        "input_manifest": (R101 / "sol_4.sha256").as_posix(),
        "market_status": "UNKNOWN",
        "market_run": "STOP",
        "actual_execution_status": "UNKNOWN",
        "scope": {"first_decision_month": timeline[0]["month"], "last_decision_month": LAST_SIGNAL},
        "windows": windows,
        "calendar_profiles": profiles,
        "early_120": early_profile(early_bounds),
        "early_37": early_37,
        "frozen_s03_y25_months_ge200_upper": (
            diagnostic["thresholds_by_month"]["200"]["s03_before"]
            + early_37["253"]["threshold_counts"]["closes"]["200"]["GUARANTEED"]
        ),
        "future_diagnostic": diagnostic,
        "evaluation_only_december_2021": dated[TERMINAL_MONTH],
        "registry_survivorship": survivorship,
    }
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out, "months.csv", months)
    write_csv(out, "windows.csv", windows)
    write_csv(out, "early_bounds.csv", early_bounds)
    write_csv(out, "s03_s04_obstacles.csv", path_rows)
    write_csv(out, "future_filter_by_year.csv", yearly)
    write_csv(out, "synthetic_registry_snapshots.csv", registry_table(snapshots))
    write_json(out, "supplier_spec.json", specification())
    write_json(out, "summary.json", summary)
    (out / "section.md").write_text(render_section(summary, early_bounds, windows), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
