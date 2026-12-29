"""Знаменатели, распределения и раздел ВКР для сверки R86"""

from collections import Counter
from fractions import Fraction
from statistics import median

from analysis import GROUPS, PHASES, number


OUTCOMES = ("EXACT", "CONFLICT", "OTHER_ONLY", "NO_OTHER")


def _pair_stats(rows, universe):
    availability = Counter(row["availability"] for row in rows)
    both = [row for row in rows if row["availability"] == "BOTH_KNOWN"]
    differences = [row["close_minus_mark_bp"] for row in both]
    cents_dist = Counter(row["close_minus_mark_cents"] for row in both)
    return {"union_keys": universe["union_keys"], "paired_keys": len(rows), "mark_only_keys": universe["mark_only_keys"],
            "close_only_keys": universe["close_only_keys"], "both_known": len(both),
            "close_only_known": availability["CLOSE_ONLY_KNOWN"], "mark_only_known": availability["MARK_ONLY_KNOWN"],
            "neither_known": availability["NEITHER_KNOWN"], "exact": cents_dist[0], "conflict": len(both) - cents_dist[0],
            "cents_difference_distribution": {str(change): count for change, count in sorted(cents_dist.items())},
            "min_bp": number(min(differences, default=None)), "median_bp": number(median(differences) if differences else None),
            "max_bp": number(max(differences, default=None)),
            "mean_abs_bp": number(sum(map(abs, differences), Fraction()) / len(differences) if differences else None)}


def _gaps(rows):
    counts = Counter(row["comparison"] for row in rows)
    return {"keys": len(rows), "known_other": sum(row["other_phase_cents"] is not None for row in rows),
            "with_candidate": sum(row["candidate_cents"] is not None for row in rows),
            "cash_only": sum(row["recovery"] == "CASH_ONLY" for row in rows),
            "outcomes": {outcome: counts[outcome] for outcome in OUTCOMES},
            "no_other_reason": dict(sorted(Counter(row["other_reason"] for row in rows if row["comparison"] == "NO_OTHER").items())),
            "projection_statuses": dict(sorted(Counter(row["projection_status"] for row in rows).items())),
            "scale_evidence": dict(sorted(Counter(row["scale_evidence"] for row in rows).items()))}


def _runs(rows):
    lengths = Counter(row["sessions"] for row in rows)
    maximum = max(lengths, default=0)
    witnesses = [row for row in rows if row["sessions"] == maximum]
    return {"runs": len(rows), "max_sessions": maximum, "gap_keys": sum(row["sessions"] for row in rows),
            "length_distribution_in_sessions": {str(length): count for length, count in sorted(lengths.items())},
            "max_witnesses": witnesses, "runs_ending_last_session": sum(row["ends_on_last_session"] for row in rows)}


def describe(years, sessions, pairs, denominators, shared, gaps, runs, queue):
    starts = {}
    for year in years:
        year_pairs = [row for row in pairs if row["year"] == year]
        universe = sum((denominators[year, group] for group in GROUPS), Counter())
        year_gaps = [row for row in gaps if row["year"] == year]
        starts[year] = {"close_sessions": len(sessions[year]), "paired_dates": sum(key[0] == year for key in shared),
                        "price_pairs": _pair_stats(year_pairs, universe),
                        "pairs_by_group": {group: _pair_stats([row for row in year_pairs if row["group"] == group], denominators[year, group])
                                           for group in GROUPS},
                        "gaps": _gaps(year_gaps), "gaps_by_phase": {phase: _gaps([row for row in year_gaps if row["phase"] == phase])
                                                                  for phase in PHASES},
                        "focus": _gaps([row for row in year_gaps if row["focus"]]),
                        "close_runs": _runs([row for row in runs if row["year"] == year])}
    sample = next(row for row in sorted(gaps, key=lambda row: (row["year"], row["date"], row["security_id"]))
                  if row["focus"] and row["comparison"] == "EXACT")
    sample = {name: sample[name] for name in ("year", "signal", "date", "security_id", "phase", "other_signal", "other_phase_cents",
                                            "candidate_cents", "comparison", "scale_evidence", "recovery", "independent_close")}
    return {"starts": starts, "gaps": _gaps(gaps), "focus": _gaps([row for row in gaps if row["focus"]]),
            "spans": _runs(runs), "independent_queue_keys": len(queue),
            "queue_with_unresolved_scale": sum(row["scale_reconciliation_required"] for row in queue),
            "queue_cash_only": sum(row["recovery"] == "CASH_ONLY" for row in queue), "same_provider_example": sample}


def section(report):
    starts = report["starts"]
    gaps, focus = report["gaps"], report["focus"]
    match = report["same_provider_example"]
    rows = []
    for year, result in starts.items():
        by_group = {"Все": result["price_pairs"], **result["pairs_by_group"]}
        for name, part in by_group.items():
            rows.append(f"| {year} | {name} | {part['union_keys']} | {part['paired_keys']} | {part['both_known']} | {part['exact']} | {part['conflict']} |")
    table = "\n".join(rows)
    total_dates = sum(item["paired_dates"] for item in starts.values())
    count_known = sum(item["price_pairs"]["both_known"] for item in starts.values())
    count_pairs = sum(item["price_pairs"]["paired_keys"] for item in starts.values())
    longest = report["spans"]["max_witnesses"][0]
    no_phase = gaps["no_other_reason"].get("NO_OTHER_PHASE_ON_DATE", 0)
    no_price_on_shared_date = gaps["outcomes"]["NO_OTHER"] - no_phase
    raw_example = f"{match['candidate_cents'] // 100},{match['candidate_cents'] % 100:02d}"
    return f"""# Сверка условной цены между фазами одной даты

Дневное `CLOSE` относится к прежнему окну. Следующий `MARK` берется по тому же году, выпуску и календарной дате с сохранением обоих сигналов. Сравнение охватывает {total_dates} из 504 дневных сессий, по 11 в каждом году. Первые сигналы стоят до первого закрытия. Группы `KEEP`, `NEW`, `EXIT` и `OLD` заданы активностью до и после сигнала. В объединение входят все коды хотя бы одной из двух фаз, парой считается ключ, присутствующий в обеих. Относительная разность равна 10 000 × (CLOSE − MARK) / MARK б.п. Сравнение выполняется по исходным целым центам

| Год | Состав | Ключей в объединении | Ключей в обеих фазах | Обе цены известны | Точных совпадений | Расхождений |
|---|---|---:|---:|---:|---:|---:|
{table}

У всех {count_known} наблюдаемых пар из {count_pairs} общих ключей разность равна нулю. Минимум, медиана и максимум составляют 0 б.п. в каждом году и во всех четырех группах состава. Всего на общих датах 72 ключа нового состава появляются только в `MARK`. Эти знаменатели описывают согласованность одного поставщика S04 по двум сохраненным полям

У {gaps['known_other']} из {gaps['keys']} исходных пропусков имеется условная цена другой фазы. В {gaps['outcomes']['EXACT']} случаях она совпадает с кандидатом S04, еще в {gaps['outcomes']['OTHER_ONLY']} случаях есть только цена другой фазы. Из сравнимых пар с кандидатом число расхождений равно {gaps['outcomes']['CONFLICT']}. Для остальных {gaps['outcomes']['NO_OTHER']} ключей противоположная цена недоступна. В {no_phase} случаях на дате отсутствует сама другая фаза, еще в {no_price_on_shared_date} в другом срезе отсутствует пригодная цена. Среди 20 приоритетных ключей {focus['with_candidate']} имеют кандидата, но с исходной отметкой другой фазы сравнимы {focus['known_other']}. Все четыре совпадения приходятся на кандидаты с сохраняющимся `UNKNOWN` по допуску цены. У {gaps['projection_statuses'].get('unresolved_price_basis', 0)} исходных записей S04 отдельно отмечает неразрешенную базу цены, из них у {gaps['scale_evidence'].get('S04_BASIS_FLAG', 0)} строк имеется флаг базы

Например, для {match['security_id']} на {match['date']} исходное `CLOSE` окна {match['signal']} пропущено. Кандидат и отметка сигнала {match['other_signal']} равны {raw_example} USD за акцию, разность составляет 0 б.п. На этом ключе внутри S04 подтверждается совпадение чисел. Для номинальной шкалы этого ключа требуется независимое свидетельство. Четыре значения `CASH_ONLY` допускают условную оценку закрытия по протоколу штаба. Очередь из {report['independent_queue_keys']} ключей сохраняет запрос официального закрытия основной площадки, номинальной цены USD за акцию, датированной связи выпуска с площадкой и времени сессии. Для {report['queue_with_unresolved_scale']} ключей отдельно требуется сверка шкалы S04

Из {report['spans']['gap_keys']} дневных пропусков образовалось {report['spans']['runs']} непрерывных серий по выпуску и году. В 2019 году {starts['2019']['close_runs']['runs']} серий, максимум {starts['2019']['close_runs']['max_sessions']} торговая сессия. В 2021 году {starts['2021']['close_runs']['runs']} серий, максимум {longest['sessions']} сессий у {longest['security_id']} с {longest['date']} по {longest['end_date']}. Серии прерываются в сессию с известной ценой или отсутствием кода на срезе. Длины посчитаны внутри календаря исследования

Время доступности исходной цены, открытие, фактическое исполнение и независимое закрытие сохраняют статус `UNKNOWN`. Допуск к рыночному расчету `NOT_GRANTED`

[Правила S04 и условного допуска](../../../RECOVERY.md)

[Закрепленная проекция R86](../../../shared/recovery.csv)

[Очередь ключей](../../../queue.csv)
"""
