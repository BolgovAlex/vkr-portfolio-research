"""Воспроизведение ценовых масок и датированного моста R102."""

import argparse
import csv
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit import (
    FIRST, LAST, TERMINAL, audit_future, compare_early, monthly_audit, pre_signal,
    priority_queue, window_coverage,
)
from examples import bridge_examples

R102 = Path("research/hq_reviews/r102")
R101 = R102.with_name("r101")
BASE = "4afdfa727c84db6fefa8a0b36273502a7303264c"


def read_rows(root, name):
    path = root / name
    open_file = gzip.open if path.suffix == ".gz" else open
    with open_file(path, "rt", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_output(out, name, rows, columns=None):
    columns = list(rows[0]) if columns is None else columns
    with (out / name).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summed(rows, field):
    return sum(row[field] for row in rows)


def limits(rows, field):
    values = [row[field] for row in rows]
    return [min(values), max(values)]


def early_metrics(comparison, targets):
    info = {}
    for kind in ("close", "bars"):
        for length in (21, 63, 253):
            rows = [
                row for row in comparison if row["mask"] == kind and row["sessions_including_signal"] == length
            ]
            info[f"{kind}{length}"] = {
                "months": len(rows),
                "r101_covered_sum": summed(rows, "r101_covered"),
                "r102_covered_sum_same_length": summed(rows, "r102_covered_same_length"),
                "gap_sum": summed(rows, "gap_old_minus_new"),
                "nested_membership_explanation_min_sum": summed(rows, "nested_membership_effect_lo"),
                "nested_membership_explanation_max_sum": summed(rows, "nested_membership_effect_hi"),
                "nested_residual_min_sum": summed(rows, "nested_residual_lo"),
                "nested_residual_max_sum": summed(rows, "nested_residual_hi"),
                "nested_gap_explainable_months": summed(rows, "nested_gap_explainable_by_membership_alone"),
                "count_gap_range": limits(rows, "gap_old_minus_new"),
                "share_gap_pp_range": limits(
                    [{"value": float(row["r101_minus_r102_pp"])} for row in rows], "value"
                ),
            }
    quotas = {
        str(percent): {
            "required_range": limits(targets, f"required_{percent}pct"),
            "required_certifications_sum": summed(targets, f"unproven_links_to_certify_{percent}pct"),
            "conditional_gap_p_range": limits(targets, f"price_gap_if_p_all_verified_{percent}pct"),
            "conditional_gap_p_sum": summed(targets, f"price_gap_if_p_all_verified_{percent}pct"),
            "conditional_gap_nominal_range": limits(targets, f"price_gap_if_close253_all_verified_{percent}pct"),
        }
        for percent in (90, 95)
    }
    return {
        "months": len(targets),
        "r101_members_range": limits(comparison, "r101_members"),
        "r102_members_range": limits(comparison, "r102_members"),
        "members_gap_range": limits(comparison, "member_gap_old_minus_new"),
        "r102_member_rows": summed(targets, "members"),
        "mask_comparison": info,
        "quotas": quotas,
    }


def observability_metrics(observability):
    mask_counts = {}
    for row in observability:
        record = mask_counts.setdefault(row["mask"], Counter())
        for field in ("signal_rows", "close_next_yes", "close_next_no", "close_next_unknown",
                      "close_month_end_yes", "close_month_end_no", "close_month_end_unknown"):
            record[field] += row[field]
    return {name: dict(counts) for name, counts in mask_counts.items()}


def queue_prefix(queue):
    result = []
    recovery = sorted((row for row in queue if row["price_recovery_priority"]),
                      key=lambda row: row["price_recovery_priority"])
    for lane, ordered in (("LINK_VERIFICATION", queue), ("PRICE_HISTORY_RECOVERY", recovery)):
        for requested in (10, 25, 50, 100):
            subset = ordered[:requested]
            result.append({
                "lane": lane, "checked_series_budget": requested,
                "series_in_prefix": len(subset),
                "candidate_month_keys": summed(subset, "affected_months"),
                "candidate_p_ready_month_keys": summed(subset, "p_ready_months"),
                "candidate_p_not_ready_month_keys": summed(subset, "p_missing_months"),
                "historical_links_certified_by_projection": 0,
                "status": "UNKNOWN",
            })
    return result


GAP_FIELDS = (
    "month", "signal", "series", "spell", "history_close", "history_adj", "history_bars",
    "sources253", "next_session", "close_next", "month_end", "close_end", "member_end", "actual_execution_status",
)


def next_price_gaps(months, grouped, after):
    output = []
    for row in months:
        signal = row["signal"]
        for record in grouped[signal]:
            if not record["masks"]["p"]:
                continue
            outcome = after.get((signal, record["series"]), {})
            if outcome.get("close_next") == "1":
                continue
            output.append({
                "month": row["month"], "signal": signal, "series": record["series"], "spell": record["spell"],
                "history_close": record["close"], "history_adj": record["adj"], "history_bars": record["bars"],
                "sources253": record["sources253"],
                "next_session": outcome.get("next_session"), "close_next": outcome.get("close_next") or "UNKNOWN",
                "month_end": outcome.get("month_end"), "close_end": outcome.get("close_end") or "UNKNOWN",
                "member_end": outcome.get("member_end") or "UNKNOWN", "actual_execution_status": "UNKNOWN",
            })
    return output


def digits(value):
    return f"{value:,}".replace(",", " ")


def interval(value):
    lo, hi = value
    return f"{lo}-{hi}" if lo != hi else str(lo)


def render_section(summary, comparison):
    early = summary["early"]
    close = early["mask_comparison"]["close253"]
    bars = early["mask_comparison"]["bars253"]
    evidence = summary["observability"]
    dec = next(
        row for row in comparison
        if row["month"] == FIRST and row["mask"] == "close" and row["sessions_including_signal"] == 253
    )
    quota90, quota95 = early["quotas"]["90"], early["quotas"]["95"]
    composition_percent = 100 * close["nested_membership_explanation_max_sum"] / close["gap_sum"]
    composition_percent_text = f"{composition_percent:.2f}".replace(".", ",")
    p_without_single_source = evidence["p"]["signal_rows"] - evidence["p_source1"]["signal_rows"]
    following_gap = summary["p_next_gap_cases"]
    gap_example = ""
    if len(following_gap) == 1 and following_gap[0]["close_next"] == "0":
        case = following_gap[0]
        gap_example = (
            f" На сигнале {case['signal']} у этого ряда есть все 253 уровня. "
            f"На {case['next_session']} и к границе следующего месяца допустимой отметки в этой маске нет."
        )
    share_old = f"{100 * dec['r101_covered'] / dec['r101_members']:.2f}".replace(".", ",")
    share_new = f"{100 * dec['r102_covered_same_length'] / dec['r102_members']:.2f}".replace(".", ",")
    outlines = "\n".join(
        f"| {name} | {digits(evidence[name]['signal_rows'])} | "
        f"{digits(evidence[name]['close_next_yes'])} | {digits(evidence[name]['close_next_no'])} |"
        for name in ("all", "close22", "close64", "close253", "bars22", "bars64", "bars253", "p", "p_source1")
    )
    return f"""# История цены по архивным обозначениям

На 300 сигналах с декабря 1996 по ноябрь 2021 в реконструкции есть {digits(evidence['all']['signal_rows'])} ключей даты и архивной серии. Устойчивый выпуск, класс, первичная площадка и исходная версия на момент сигнала остаются UNKNOWN. В отбор входят только допустимые завершенные наблюдения по дату сигнала включительно. Окно из 22, 64 или 253 уровней дает 21, 63 или 252 ценовых перехода

| Маска на сигнале | Ключей | Условное закрытие следующей сессии есть | Флаг отсутствия допустимого закрытия |
| --- | ---: | ---: | ---: |
{outlines}

Порог P требует 253 пары закрытий и положительных скорректированных значений, известный конфликт исключается. Среди прошедших P число ключей с флагом отсутствия условного закрытия следующей сессии равно {digits(evidence['p']['close_next_no'])}. Исходная маска сигнала сохраняет эти ключи.{gap_example} Высокое покрытие после сигнала относится к той же поздней версии архива, где обе маски построены по буквальным обозначениям. Оно не дает независимой проверки цены или исполнения. Нулевую длину пригодного ряда на сигнале имеют {digits(evidence['zero_signal_close']['signal_rows'])} ключей, укороченную положительную историю до 253 сессий имеют {digits(evidence['short_close253']['signal_rows'])}. Ноль в маске означает отсутствие сопоставленной пригодной отметки в данной проекции. Два или более кода источника в окне видны у {digits(evidence['multiple_sources253']['signal_rows'])} ключей. Требование одного кода сокращает P на {digits(p_without_single_source)} ключей. Число пробелов следующей сессии после этого фильтра равно {digits(evidence['p_source1']['close_next_no'])}. Один код сам по себе не подтверждает масштаб цены. Число отмеченных конфликтов в выданной панели равно {evidence['known_conflict']['signal_rows']}. Воспроизводимая проверка отрицательного случая выполнена на вымышленном источнике

## 37 ранних дат и предел объяснения разрыва

Сопоставление использует одинаковые даты и длины 21, 63 и 253 уровня. Пороги модели 22 и 64 показаны отдельно. Размер списка R101 равен {interval(early['r101_members_range'])}, реконструкции R102 - {interval(early['r102_members_range'])}. При 253 закрытиях сумма счетчиков R101 по датам равна {digits(close['r101_covered_sum'])}, число ключей даты и серии R102 - {digits(close['r102_covered_sum_same_length'])}. Суммарная разность равна {digits(close['gap_sum'])}. Для свечей той же длины разность равна {digits(bars['gap_sum'])}

Пусть старый список A содержит N_A членов, текущий список B - N_B, а C_A и C_B имеют нужную историю. При искусственном вложении B в A число исключенных покрытых членов лежит между max(0, C_A-N_B) и min(C_A, N_A-N_B). Это достижимые границы, потому что из N_A-N_B исключений можно выбирать покрытые и непокрытые строки. При этом допущении верхняя граница вклада разницы размеров составляет {digits(close['nested_membership_explanation_max_sum'])} из {digits(close['gap_sum'])} ({composition_percent_text}%) для 253 закрытий. Минимальный остаток равен {digits(close['nested_residual_min_sum'])} и смешивает версии, маски допустимости и неизвестное соответствие обозначений

На сигнале {dec['signal']} численности равны {dec['r101_members']} и {dec['r102_members']}, пригодные закрытия есть у {dec['r101_covered']} и {dec['r102_covered_same_length']} ({share_old}% и {share_new}% своих списков). Разность {dec['gap_old_minus_new']} при условии вложения распадается на {dec['nested_membership_effect_lo']}-{dec['nested_membership_effect_hi']} из-за размера и {dec['nested_residual_lo']}-{dec['nested_residual_hi']} оставшегося расхождения. Без общего списка ключей пересечение покрытых множеств допускает от 0 до {dec['unlinked_coverage_overlap_hi']}. Эта неопределенность исключает вывод о числе пропущенных цен, переименований или делистингов

## Приоритет восстановления связей

Для 90% текущего архивного списка нужно {interval(quota90['required_range'])} проверенных связей с подходящей ценой на дату. Для 95% нужно {interval(quota95['required_range'])}. Если подтвердить все текущие серии с P, еще потребуются {interval(quota90['conditional_gap_p_range'])} и {interval(quota95['conditional_gap_p_range'])} связей с дополнительной ценовой предысторией на дату соответственно. Числа описывают ключи даты и серии, одна документированная связь может покрыть несколько месяцев. Для {summary['queue']['series']} технических обозначений собраны два порядка запроса по числу затронутых месяцев и порогов. Первый проверяет связи у серий с достаточной историей. Второй выделяет серии, для которых нужны и связь, и ценовые сведения. Это очередь запроса свидетельств по старым данным. Входы решения строятся независимо от нее и от следующей цены

Датированный мост принимает только версии связей и документы, доступные строго до сигнала, и связывает их с состоянием реестра на эффективную дату. В учебной ленте один выпуск сохраняется после переименования, повторное обозначение другого эмитента дает другой выпуск, а подтвержденный перерыв отличается от случая без документа. Конфликт класса и одна отметка для двух активных выпусков дают STOP. Исходная шкала и площадка цены записываются отдельно. Фактическое исполнение, объем аукциона, стакан и проскальзывание остаются UNKNOWN

В первом окне есть {summary['windows'][0]['archive_signal_months']} месяцев сырья с архивными ключами. Во всех {summary['windows'][0]['p_ge200_months']} месяцах P содержит как минимум 200 архивных обозначений. Исторически пригодный состав рынка остается UNKNOWN. В более длинные окна входит еще 11 срезов января-ноября 1996 года, получаем {summary['windows'][1]['archive_signal_months']} месяцев. Полных лет, пройденных широким счетом, в R102 ноль. Переход к расчету остается STOP до появления датированного реестра, документированных связей и отдельного допуска
"""


def run(root, out):
    timeline = read_rows(root, R101 / "shared/timeline.csv")
    calendar = read_rows(root, R102 / "reference/calendar.csv")
    days, grouped = pre_signal(read_rows(root, R102 / "reference/series.csv.gz"), calendar)
    windows = window_coverage(timeline, days, grouped)
    comparison, targets = compare_early(read_rows(root, R101 / "shared/early.csv"), days, grouped)
    queue = priority_queue(targets, grouped)
    prefix = queue_prefix(queue)

    after = audit_future(read_rows(root, R102 / "reference/after.csv.gz"), grouped, days)
    months, observability = [], []
    for row in timeline:
        month = row["month"]
        if FIRST <= month <= LAST:
            signal = days[month]
            counts, detail = monthly_audit(month, signal, grouped[signal], after)
            months.append(counts)
            observability.extend(detail)

    bridge = bridge_examples()
    gap_cases = next_price_gaps(months, grouped, after)
    summary = {
        "base_sha": BASE, "source_manifest": (R102 / "sol_4.sha256").as_posix(),
        "market_status": "UNKNOWN", "market_run": "STOP", "actual_execution_status": "UNKNOWN",
        "historical_issue_link_status": "UNKNOWN", "verified_issue_links_in_inputs": 0,
        "projection_only": True, "windows": windows,
        "p_next_gap_cases": gap_cases,
        "observability": observability_metrics(observability),
        "early": early_metrics(comparison, targets),
        "queue": {"series": len(queue), "prefix": prefix, "link_status": "UNKNOWN"},
        "bridge_synthetic": dict(sorted(Counter(row["status"] for row in bridge).items())),
        "terminal_2021_12": {"archive_members": len(grouped[days[TERMINAL]]), "decision": "NONE"},
    }
    out.mkdir(parents=True, exist_ok=False)
    for name, result in (
        ("months.csv", months), ("observability.csv", observability), ("windows.csv", windows),
        ("early_comparison.csv", comparison), ("coverage_targets.csv", targets),
        ("link_queue.csv", queue), ("priority_prefixes.csv", prefix), ("bridge_examples.csv", bridge),
    ):
        csv_output(out, name, result)
    csv_output(out, "p_next_gaps.csv", gap_cases, GAP_FIELDS)
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(render_section(summary, comparison), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)


if __name__ == "__main__":
    main()
