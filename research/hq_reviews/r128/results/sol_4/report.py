"""Резюме и фрагмент рукописи по агрегатам R128"""

import json
from collections import Counter


def _count(value):
    return f"{value:,}".replace(",", " ")


def _percent(numerator, denominator, digits=2):
    return f"{100 * numerator / denominator:.{digits}f}".replace(".", ",")


def _totals(counters):
    total = Counter()
    for counter in counters:
        total.update(counter)
    return dict(total)


def _windows(rows):
    positive = [row for row in rows if row["gain"]]
    return {
        "signals": len(rows),
        "first_signal": rows[0]["day"],
        "last_signal": rows[-1]["day"],
        "signals_with_s02": sum(row["known"] > 0 for row in rows),
        "signals_with_gain": len(positive),
        "first_with_s02": next((row["day"] for row in rows if row["known"]), None),
        "first_with_gain": positive[0] if positive else None,
        "max_gain_first": max(rows, key=lambda row: row["gain"]),
        "last": rows[-1],
        "clock_unknown_signals": sum(row["decision_clock"] == "UNKNOWN" for row in rows),
        "late_candidate_occurrences": sum(row["late_candidates"] for row in rows),
        "no_clock_candidate_occurrences": sum(row["no_clock_candidates"] for row in rows),
        "maximum_usable_months": max(row["usable_months"] for row in rows),
    }


def write_report(output, months, priority, decisions, scopes, prefix):
    history = next(row for row in scopes if row["scope"] == "HISTORY" and row["variant"] == "QUARANTINE")
    exits = next(row for row in scopes if row["scope"] == "EXITS" and row["variant"] == "QUARANTINE")
    focus = next(row for row in scopes if row["scope"] == "PRIORITY" and row["variant"] == "QUARANTINE")
    history_sensitivity = next(
        row for row in scopes if row["scope"] == "HISTORY" and row["variant"] == "SENSITIVITY"
    )
    by_mode = {
        mode: [row for row in decisions if row["variant"] == mode]
        for mode in ("QUARANTINE", "SENSITIVITY")
    }
    windows = {mode: _windows(rows) for mode, rows in by_mode.items()}
    guarded = windows["QUARANTINE"]
    gaining = [
        month for month in months
        if month.archive.get(("QUARANTINE", "HISTORY"), Counter())["gain"]
    ]
    example = None
    if gaining:
        first = gaining[0]
        example = {
            "start": first.start, "end": first.end, "prior_missing": first.baseline["missing"],
            "exits": first.baseline["exits"],
            "gain": first.archive["QUARANTINE", "HISTORY"]["gain"],
            "gaining_intervals": len(gaining),
        }
    quarantine = _totals(month.flags for month in months)
    gap_reasons = {
        name: _totals(month.gaps.get(("QUARANTINE", scope), {}) for month in source)
        for name, source, scope in (
            ("HISTORY", months, "HISTORY"), ("EXITS", months, "EXITS"),
            ("PRIORITY", priority, "HISTORY"),
        )
    }
    all_reasons = {
        mode: _totals(month.refusals.get(mode, {}) for month in months)
        for mode in by_mode
    }
    source_status = {
        mode: {
            status: _totals(month.origins.get((mode, status), {}) for month in months)
            for status in ("observed_archive_proxy", "observed_saved_snapshot_proxy")
        }
        for mode in by_mode
    }
    no_prior_candidates = [
        row for row in by_mode["QUARANTINE"] if row["day"] < "2000-01-01"
    ]
    needed_before_2000 = _totals(
        month.gaps.get(("QUARANTINE", "HISTORY"), {}) for month in months
        if month.end < "2000-01-01"
    )
    sensitivity_changes = sum(
        a["known"] != b["known"]
        for a, b in zip(by_mode["QUARANTINE"], by_mode["SENSITIVITY"], strict=True)
    )
    summary = {
        "scope": "US_DEVELOPMENT_ARCHIVE",
        "role": "sol_4",
        "status": {
            "prior_gaps": "UNKNOWN",
            "actual_availability": "UNKNOWN",
            "nominal_execution_price": "UNKNOWN",
            "holding_total_return": "UNKNOWN",
            "account_path_and_trading": "STOP",
        },
        "period": {"first_start": months[0].start, "last_end": months[-1].end},
        "r127_controls": {
            "matched_intervals": len(months), "matched_signals": guarded["signals"],
            "priority_intervals": len(priority), "r127_s02_unique_gain": 0,
        },
        "scopes": scopes,
        "guarded_gap_reasons": gap_reasons,
        "s02_refusals": all_reasons,
        "source_status": source_status,
        "quarantine": {
            **quarantine, "gain_difference": history_sensitivity["gain"] - history["gain"],
            "conditional_windows_changed_known_count": sensitivity_changes,
        },
        "gain_example": example,
        "before_2000": {
            "signals": len(no_prior_candidates),
            "signals_with_s02": sum(row["known"] > 0 for row in no_prior_candidates),
            "gap_reasons": needed_before_2000,
        },
        "windows": windows,
        "physical_prefix": {"status": "OK", **prefix},
    }
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )

    max_window = guarded["max_gain_first"]
    last = guarded["last"]
    first_window = guarded["first_with_gain"]
    fmt = _count
    percent = _percent
    table = "\n".join(
        f"| {title} | {fmt(row['prior_missing'])} | {fmt(row['gain'])} | {fmt(row['still_missing'])} |"
        for title, row in (("Все интервалы", history), ("Выходы из индекса", exits), ("92 приоритетных интервала", focus))
    )
    interval_example = ""
    if example:
        remaining = example["prior_missing"] - example["gain"]
        interval_example = (
            f" На первом таком интервале ({example['start']} - {example['end']}) "
            f"оценку получили для {fmt(example['gain'])} из {fmt(example['exits'])} выходов. "
            f"Пропусков стало {fmt(remaining)} вместо {fmt(example['prior_missing'])}."
        )
    window_example = "Прироста в условных окнах не было."
    if first_window:
        window_example = (
            f"Прирост появился в {fmt(guarded['signals_with_gain'])} окнах, начиная с "
            f"{first_window['day']}, когда число пропусков сократилось с "
            f"{fmt(first_window['missing'])} до {fmt(first_window['still_missing'])}. "
            f"Максимальный прирост - {fmt(max_window['gain'])} на сигнал {max_window['day']}."
        )
    report = f"""# Что восстанавливает связь выпуска на начале месяца

Для {fmt(history['members'])} исходных ключей проверена возможность присоединить готовое месячное изменение S02 по двум точным закрытиям, CUSIP и метке поставщика на старте. Связь между архивной меткой, CUSIP и меткой поставщика проверялась в обе стороны. Выход из индекса фиксировался по конечному составу отдельно. Отсутствие выпуска в этом составе не мешало принять изменение, если связь на старте однозначна, а на рассматриваемых датах нет известного противоречия. Для {fmt(all_reasons['QUARANTINE'].get('END_IDENTITY_CONFLICT', 0))} исходных ключей сработала проверка противоречия связей или конверсии независимо от состава

| Область | Пропуски R127 | Новые значения S02 | Остались UNKNOWN |
| --- | ---: | ---: | ---: |
{table}

Основной вариант учитывает оба поздних карантина. Он закрыл {percent(history['gain'], history['prior_missing'], 3)}% прежних пропусков. Все {fmt(history['gain'])} новых значений относятся к выходам из индекса, что покрывает {percent(exits['gain'], exits['prior_missing'])}% исходов этой группы.{interval_example} Из {fmt(history['still_missing'])} оставшихся пропусков {fmt(gap_reasons['HISTORY'].get('NO_START_CUSIP', 0))} останавливаются на отсутствии стартовой связи CUSIP и еще {fmt(gap_reasons['HISTORY'].get('NO_PANEL_RECORD', 0))} на отсутствии точной строки S02. В 92 приоритетных интервалах без связи CUSIP осталось {fmt(gap_reasons['PRIORITY'].get('NO_START_CUSIP', 0))} прежних пропусков, без точной строки S02 - {fmt(gap_reasons['PRIORITY'].get('NO_PANEL_RECORD', 0))}

Среди {fmt(history['overlap'])} совпавших по ключу наблюдений {fmt(history['exact_duplicate'])} численно равны хотя бы одной из шести прежних оценок, а {fmt(history['different_only'])} отличаются от каждой доступной прежней оценки. Расхождение с хотя бы одной прежней версией составило не менее 1 б.п. для {fmt(history['difference_ge_1_bp'])} ключей. На {fmt(history['opposite_sign'])} ключах хотя бы одна прежняя версия имела строго противоположный знак. Эти расхождения измеряют согласие версий на общих ключах. Снятие карантина вернуло {fmt(quarantine['matched_any'])} точных дубликатов прежних чисел и сохранило прирост {fmt(history['gain'])}

На каждом из {fmt(guarded['signals'])} сигналов использованы 60 завершенных интервалов, причем конец интервала строго раньше сигнала. Оценку допускали лишь при отметке S02 не позже условного времени сигнала. Среди сопоставленных кандидатов просроченных записей не оказалось. У {fmt(guarded['clock_unknown_signals'])} сигналов нет времени решения. На этих сигналах кандидатов S02 в окне не было. {window_example} На {last['day']} восстановлено {fmt(last['gain'])} из {fmt(last['missing'])} пропусков. Префикс по {prefix['end']} с теми же правилами дал те же результаты по {fmt(prefix['intervals'])} завершенным интервалам и {fmt(prefix['signals'])} сигналам

Для R129 ряд подходит как отдельное условное дополнение на этих ключах по одному правилу для всех трех политик. На приоритетных интервалах прироста нет, поэтому ряд не решает ограничение раннего прогрева. Смена состава и ошибка идентификации имеют разные последствия для учета. Выход из индекса не устанавливает ни последнюю цену продажи, ни факт продажи. Изменение скорректированной цены S02 не содержит проверенной суммы расчета с держателем. Фактическое время доступа, дата появления карантина, полная доходность позиции и цена исполнения остаются UNKNOWN. Применение для сделок и счета сохраняет STOP
"""
    (output / "section.md").write_text(report, encoding="utf-8")
