"""Публичный повтор Sol 4 в R103 по маскам и учебной ленте."""

import argparse
import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import (
    FIRST_SHARED, FIRST_SHARED_H60, TERMINAL, archive_comparison, calendar_axis, compare_signals,
    dated_calendar, history_pools, number, observed_after, shape_month, signal_features, window_sensitivity,
)
from stress import contract_examples, execute_trials, prepare_trials, stress_summary

R103 = Path("research/hq_reviews/r103")
R102 = R103.with_name("r102")
BASE = "30aab08ef3d072174b981a27ac89838aca43eb7d"


def read_rows(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def csv_output(out, name, rows, columns=None):
    columns = list(rows[0]) if columns is None else columns
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summed(rows, field):
    return sum(int(row[field]) for row in rows if row[field] not in ("", None))


def compare_projection_on_signals(current, previous, calendar, baseline_calendar, coverage):
    for month in calendar.keys() & baseline_calendar.keys():
        if calendar[month]["signal"] != baseline_calendar[month]["signal"]:
            raise ValueError(f"STOP архивные календари расходятся на {month}")
    decisions = {row["signal"] for row in coverage if row["signal"][:7] >= FIRST_SHARED}
    shared_history = current.keys() & previous.keys()
    if not decisions <= shared_history:
        raise ValueError("STOP неполное пересечение составов на 300 датах")
    return {
        day: compare_signals(current[day], previous[day])
        for day in sorted(shared_history)
        if day != calendar[TERMINAL]["signal"]
    }


def rank_and_link_tables(projections, chosen, current, previous):
    transitions = Counter()
    queue = defaultdict(Counter)
    examples = {}
    for day in chosen:
        branch = projections[day]
        period = "EARLY_37" if day[:7] <= "1999-12" else "LATER_263"
        for (field, old, new), count in branch["transitions"].items():
            transitions[period, field, old, new] += count
        for series in sorted(branch["shared_p_rank_changed"]):
            before, after = previous[day][series].ranks, current[day][series].ranks
            gap = max(
                abs(a - b) for a, b in zip(before, after, strict=True)
                if a is not None and b is not None
            )
            if period not in examples or gap > examples[period]["max_group_change"]:
                examples[period] = {
                    "period": period, "signal": day, "series": series,
                    "r102_groups": "/".join(map(str, before)), "r103_groups": "/".join(map(str, after)),
                    "max_group_change": gap,
                }
        for direction in ("p_only_102", "p_only_103"):
            for series in branch[direction]:
                queue[series][direction] += 1
                queue[series]["early" if period == "EARLY_37" else "later"] += 1
    transition_rows = [
        {"period": period, "feature": feature, "r102_group": old, "r103_group": new, "rows": count}
        for (period, feature, old, new), count in sorted(transitions.items())
    ]
    priority = sorted(queue, key=lambda key: (-queue[key]["early"], -queue[key]["later"], key))
    link_rows = [
        {"priority": ix, "series": key, "early_p_only_months": queue[key]["early"],
         "later_p_only_months": queue[key]["later"], "p_only_102_months": queue[key]["p_only_102"],
         "p_only_103_months": queue[key]["p_only_103"],
         "identity_status": "UNKNOWN", "required_evidence": "DATED_ISSUE_CLASS_VENUE_LINK"}
        for ix, key in enumerate(priority, start=1)
    ]
    return transition_rows, link_rows, list(examples.values())


GAP_FIELDS = (
    "signal", "return_month", "series", "spell", "close_next", "close_end", "member_end",
    "next_session", "month_end", "identity_status", "execution_status",
)


def p_gaps(day, return_month, p, current, after, end_dates):
    rows = []
    for series in sorted(p):
        seen = after.get(series)
        if seen is not None and seen.close_next == seen.close_end == 1:
            continue
        next_day, last_day = end_dates.get(day, (None, None))
        rows.append({
            "signal": day, "return_month": return_month, "series": series, "spell": current[series].spell,
            "close_next": seen.close_next if seen is not None else None,
            "close_end": seen.close_end if seen is not None else None,
            "member_end": seen.member_end if seen is not None else None,
            "next_session": next_day, "month_end": last_day,
            "identity_status": "UNKNOWN", "execution_status": "UNKNOWN",
        })
    return rows


def archive_outputs(root):
    c103 = dated_calendar(read_rows(root / R103 / "reference/calendar.csv"))
    c102 = dated_calendar(read_rows(root / R102 / "reference/calendar.csv"))
    coverage = list(read_rows(root / R103 / "shared/coverage.csv"))
    calendar_axis(coverage, c103)
    f103 = signal_features(read_rows(root / R103 / "reference/series.csv.gz"), c103)
    f102 = signal_features(read_rows(root / R102 / "reference/series.csv.gz"), c102)
    composition = compare_projection_on_signals(f103, f102, c103, c102, coverage)
    comparison_days = [row["signal"] for row in coverage if row["signal"][:7] >= FIRST_SHARED]
    by_rank, priorities, rank_cases = rank_and_link_tables(composition, comparison_days, f103, f102)

    a103, d103 = observed_after(read_rows(root / R103 / "reference/after.csv.gz"), c103, f103)
    a102, d102 = observed_after(read_rows(root / R102 / "reference/after.csv.gz"), c102, f102)
    h103 = history_pools(c103, f103, a103, d103)
    h102 = history_pools(c102, f102, a102, d102)
    prior_control = {row["signal"]: row for row in read_rows(root / R102 / "acceptance/output/months.csv")}
    months, comparisons, gaps = [], [], []
    for item in coverage:
        day = item["signal"]
        comparable = composition[day] if day[:7] >= FIRST_SHARED else None
        quote_records = a103.get(day, {})
        month, p = shape_month(item, f103.get(day), h103.get(day), quote_records, comparable)
        months.append(month)
        gaps.extend(p_gaps(day, item["return_month"], p, f103.get(day, {}), quote_records, d103))
        if comparable is not None:
            if number(item["r102_p"]) != number(prior_control[day]["p"]):
                raise ValueError(f"STOP контроль P R102 расходится на {day}")
            if day[:7] >= FIRST_SHARED_H60:
                current_history = h103[day]
                if (h102[day] is None or current_history is None
                        or len(current_history["base"]) != number(item["cut1996_h60"])):
                    raise ValueError(f"STOP неверный контроль общей истории {day}")
            comparisons.append(archive_comparison(item, comparable, h103[day], h102[day], prior_control))
    return months, comparisons, by_rank, priorities, gaps, window_sensitivity(months), rank_cases


def archive_summary(months, comparisons, link_queue):
    fields = ("rows_102", "rows_103", "labels_both", "labels_only_102", "labels_only_103",
              "p_102", "p_103", "p_both", "p_only_102", "p_only_103", "shared_p_rank_changed",
              "mom21_group_changed", "mom252_group_changed", "vol63_group_changed")
    summaries = {}
    for period in ("EARLY_37", "LATER_263"):
        rows = [row for row in comparisons if row["period"] == period]
        summaries[period] = {
            "months": len(rows), **{field: summed(rows, field) for field in fields},
            "largest_p_only_signal": max(rows, key=lambda row: row["p_only_102"] + row["p_only_103"])["signal"],
        }
    valid_h60 = [row for row in comparisons if row["h60_comparison_status"] == "CONDITIONAL"]
    return {
        "composition_by_period": summaries,
        "pairwise_h60": {
            "months": len(valid_h60), "first_signal": valid_h60[0]["signal"],
            "earlier_months_unknown": len(comparisons) - len(valid_h60),
            **{field: summed(valid_h60, field) for field in (
                "h60_102", "h60_103", "h60_both", "h60_only_102", "h60_only_103"
            )},
        },
        "p_missing_next": summed(months, "p_missing_next"), "p_missing_end": summed(months, "p_missing_end"),
        "p_next_unknown": summed(months, "p_next_unknown"), "p_end_unknown": summed(months, "p_end_unknown"),
        "link_queue_series": len(link_queue),
    }


def digits(value):
    return f"{int(value):,}".replace(",", " ")


def decimal_text(value):
    return f"{float(value):.2f}".replace(".", ",")


def render_section(summary, execution, archive_windows):
    diagnostics = summary["archive"]
    early = diagnostics["composition_by_period"]["EARLY_37"]
    later = diagnostics["composition_by_period"]["LATER_263"]
    paired = diagnostics["pairwise_h60"]
    all_bands = {r["band"]: r for r in execution if r["series"] == "ALL"}
    early_rate = decimal_text(100 * Fraction(early["shared_p_rank_changed"], early["p_both"]))
    later_rate = decimal_text(100 * Fraction(later["shared_p_rank_changed"], later["p_both"]))
    case = summary["rank_examples"][0]
    bands = "\n".join(
        f"| {r['band']} | {r['conditional_fills']} | {r['limit_misses']} | "
        f"{decimal_text(100 * Fraction(r['miss_fraction_exact']))}% | "
        f"{r['max_adverse_move_bp']} | {digits(r['fee_micro'])} |"
        for r in all_bands.values()
    )
    signed10 = decimal_text(Fraction(all_bands["10_BP"]["signed_move_avg_bp_exact"]))
    fifty = {r["variant"]: r for r in archive_windows if r["years"] == 50}
    twenty_five = {r["variant"]: r for r in archive_windows if r["years"] == 25}
    coverage = []
    for years in (25, 35, 40, 50):
        results = {r["variant"]: r for r in archive_windows if r["years"] == years}
        coverage.append(
            f"| {years} | {results['BASE']['raw_archive_months']} | {results['BASE']['h60_ge16_months']} | "
            f"{results['FULL_BARS']['h60_ge16_months']} | {results['ONE_SOURCE']['h60_ge16_months']} | "
            f"{results['BOTH']['h60_ge16_months']} | {results['BASE']['h60_ge16_months_full_mask']} |"
        )
    coverage_table = "\n".join(coverage)
    return f"""# Исполнение на учебных ценах и устойчивость архивного покрытия

## Лимит, тик и покупательная способность

До появления следующей цены фиксируются направления, количества и резерв. Лимит в центах равен отметке плюс или минус целая часть произведения отметки на предел в б.п., деленного на 10 000. Для покупки это округление вниз, для продажи вверх. При 10 б.п. лимиты покупки и продажи TEST_A равны 1001 и 999, TEST_B - 2002 и 1998. Сделка допустима в точке касания. Резерв покупки q по лимиту L равен q × L × 10 003 миллионных USD. Сбор при исполнении по цене c равен 3c миллионных USD на акцию

Например, при кассе 10 013 003 покупка одной TEST_A помещается в резерв ровно. Продажа двух TEST_B по 1998 приносит 39 948 012 миллионных USD следующему шагу. При одновременной подаче комиссия 14 991 уже учтена в списании и поступлении. Если TEST_A не проходит лимит, заявка TEST_B по кассе не пересчитывается

В каждом из 300 учебных месяцев отдельно испытаны покупка и продажа одной акции каждой бумаги при достаточных деньгах и остатках. На один лимит приходится 1200 изолированных заявок. Неблагоприятный сдвиг измеряется от первоначальной отметки в направлении сделки, комиссия вынесена отдельно

| Предел | Условно исполнено | Пропущено по лимиту | Доля пропуска | Максимальный неблагоприятный сдвиг, б.п. | Комиссия, миллионные USD |
| --- | ---: | ---: | ---: | ---: | ---: |
{bands}

Один цент равен 10 б.п. для TEST_A и 5 б.п. для TEST_B. Поэтому одинаковый шаг в центах задает разные относительные ограничения. Лимит 1 б.п. округляется до отметки у обеих бумаг. При 10 б.п. среднее подписанное отклонение среди исполненных равно {signed10} б.п., при 25 б.п. оно равно нулю. Сужение лимита отсекло часть неблагоприятных цен и изменило знаменатель среднего. Комиссия остается 3 б.п. от исполненного номинала. Условные исполнения иллюстрируют механику заявки при заданной цене. Глубина стакана, очередность и фактическое исполнение остаются UNKNOWN

## Две реконструкции при одной ценовой версии

На первых 37 датах R102 имеет {digits(early['p_102'])}, R103 - {digits(early['p_103'])} пар даты и обозначения с P. Совпадающих пар {digits(early['p_both'])}. Прирост {digits(early['p_103'] - early['p_102'])} равен {digits(early['p_only_103'])} парам только в R103 за вычетом {digits(early['p_only_102'])} только в R102. У совпавших обозначений длины истории, свечи, счетчики источников и конфликты совпадают. На следующих 263 датах соответствующие односторонние числа равны {digits(later['p_only_103'])} и {digits(later['p_only_102'])}. Это изменение состава на фиксированной версии цен. Для связи обозначений с выпусками выделено {diagnostics['link_queue_series']} технических ключей

Смена списка меняет относительные группы даже у общего P. Хотя бы одна из трех групп изменилась у {digits(early['shared_p_rank_changed'])} из {digits(early['p_both'])} общих пар ({early_rate}%) на первых 37 датах и у {digits(later['shared_p_rank_changed'])} из {digits(later['p_both'])} ({later_rate}%) на остальных 263. На сигнале {case['signal']} у технического ключа {case['series']} тройка групп меняется с {case['r102_groups']} до {case['r103_groups']}. Один ключ считается один раз независимо от числа изменившихся групп. Сами цены и доходности из этих групп неизвестны

H60 сопоставлен на {paired['months']} датах с февраля 2001 года. В R102 {digits(paired['h60_102'])} пар, в R103 {digits(paired['h60_103'])}, в пересечении {digits(paired['h60_both'])}. До общей полной предыстории парное сравнение UNKNOWN. Следующая отметка закрытия отсутствует по маске у {digits(diagnostics['p_missing_next'])} пар P на 600 сигналах, отметка конца месяца - у {digits(diagnostics['p_missing_end'])}. Эти наблюдения не входят в отбор на исходном сигнале

## Длина диагностического покрытия

| Горизонт, лет | Месяцы с сырым составом | H60 от 16 | H60 с полными свечами | H60 при одном коде | Оба требования | Базовый H60 целиком в области маски с 1990 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{coverage_table}

Полные свечи и один код применены к текущему P и к каждому из 60 предшествующих месяцев. Для варианта с одним кодом также проверяется совпадение источника в двух концах каждого прошлого месячного интервала. На 25-летнем окне совместное требование оставляет {twenty_five['BOTH']['h60_ge16_months']} месяца и {twenty_five['BOTH']['full_return_years_h60_ge16']} полных календарных лет диагностического покрытия. На 50-летнем окне вариант одного кода дает {fifty['ONE_SOURCE']['h60_ge16_months']} месяц суммарно, самый длинный непрерывный участок составляет {fifty['ONE_SOURCE']['longest_h60_ge16_months']} месяц подряд. Область полной маски неторговых дней начинается позже раннего архива. Диагностическая ширина относится к реконструированному списку и наблюдаемости, идентичность выпусков и знаменатель широкого рынка остаются UNKNOWN. В R103 завершено 0 лет широкого счета, рыночный расчет STOP
"""


def run(root, out):
    prepared = prepare_trials(read_rows(root / R103 / "shared/test_signal.csv"))
    trades = execute_trials(prepared, read_rows(root / R103 / "shared/test_later.csv"))
    stress = stress_summary(trades)
    months, comparisons, ranks, links, gaps, windows, rank_cases = archive_outputs(root)
    summary = {
        "base_sha": BASE, "source_manifest": (R103 / "sol_4.sha256").as_posix(),
        "market_status": "UNKNOWN", "market_run": "STOP", "actual_execution_status": "UNKNOWN",
        "wide_market_account_years": 0, "synthetic_isolated_trials": len(trades),
        "synthetic_bands": [row for row in stress if row["series"] == "ALL"],
        "archive": archive_summary(months, comparisons, links), "window_sensitivity": windows,
        "rank_examples": rank_cases,
        "terminal_2021_12": {"kind": "EVALUATION_ONLY", "has_next_decision": False},
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (
        ("months.csv", months), ("archive_comparison.csv", comparisons), ("rank_transitions.csv", ranks),
        ("link_priority.csv", links), ("windows.csv", windows), ("execution_trials.csv", trades),
        ("rank_examples.csv", rank_cases),
        ("execution_limits.csv", stress),
    ):
        csv_output(out, name, result)
    csv_output(out, "p_quote_gaps.csv", gaps, GAP_FIELDS)
    (out / "contract_examples.json").write_text(
        json.dumps(contract_examples(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, stress, windows), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    paths = parser.parse_args()
    run(paths.root, paths.output)


if __name__ == "__main__":
    main()
