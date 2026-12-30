"""Офлайн-применение статусов S04 до 31.12.2021"""

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2]))

from r127 import feed

from api import UNKNOWN
from audit import COUNT_FIELDS, PREFIX, audit


EVIDENCE = {
    "CASH": "Датированные условия права, сумма и подтвержденный срок расчета",
    "MISSING_CASH_EVIDENCE": "Полная дневная запись денежного события",
    "UNIT_BASIS": "Условия корпоративного события и проверка единицы между сессиями",
    "QUOTE": "Бар нужной сессии и доказательство условной номинальной базы",
    "SHARE_FACTOR": "Подтвержденный коэффициент количества от того же якоря",
    "STRICT_TIME": "Время получения цены, статуса и версии относительно среза",
}


def summarize(data, physical_prefix):
    totals = data["totals"]
    prefix = ("MATCH" if (data["prefix_hash"], data["prefix_paths"], data["prefix_sessions"])
              == (physical_prefix["prefix_hash"], physical_prefix["prefix_paths"], physical_prefix["prefix_sessions"])
              else "STOP")
    if prefix != "MATCH":
        raise ValueError(f"{PREFIX}: PHYSICAL_PREFIX_MISMATCH")
    obstacle_counts = {kind: sum(row["paths"] for (k, _), row in data["blockers"].items() if k == kind)
                       for kind in sorted({k for k, _ in data["blockers"]})}
    return dict(
        scope="R127_US_S04_ARCHIVAL_CONDITIONAL",
        first_anchor=min(data["monthly"]), last_anchor=max(data["monthly"]),
        last_session=feed.END, covered_anchors=len(data["monthly"]),
        entry_rows=totals["entry_rows"], path_rows=totals["path_rows"],
        **{field: totals[field] for field in COUNT_FIELDS},
        false_rule_refusal_sessions=totals["quote_refusals"] + totals["cash_and_quote_sessions"],
        false_rule_refused_paths=totals["paths_with_quote_refusal"] + totals["new_refused_paths"],
        **data["chronology"], first_obstacles_by_type=obstacle_counts,
        physical_prefix=dict(through=PREFIX, status=prefix, paths=data["prefix_paths"],
                             sessions=data["prefix_sessions"]),
        spendable=UNKNOWN, actual_trading_status=UNKNOWN, historical_access=UNKNOWN,
        strict_admission="STOP", account_posting="STOP",
    )


def queue_rows(data):
    queue = [
        dict(obstacle=kind, first_reason=reason, paths=row["paths"], anchor_signals=len(row["signals"]),
             first_session=row["first"], last_first_session=row["last"], evidence_needed=EVIDENCE[kind])
        for (kind, reason), row in data["blockers"].items()
    ]
    return sorted(queue, key=lambda row: (-row["paths"], row["obstacle"], row["first_reason"]))


def ru_day(value):
    y, m, d = value.split("-")
    return f"{d}.{m}.{y}"


def section(summary, data):
    month = next(a for a, counts in sorted(data["monthly"].items()) if counts["cash_and_valuation_sessions"])
    example = data["monthly"][month]
    obstacles = summary["first_obstacles_by_type"]
    entry_basis = data["blockers"].get(("UNIT_BASIS", "ENTRY_BASIS_EVENT"), {}).get("paths", 0)
    return f"""# Номинальная цена, единица акции и кассовое препятствие S04

На {summary['covered_anchors']} якорях обработаны {summary['paths']} путей и {summary['expected_sessions']} сессий пути. Одна сессия здесь означает ключ «якорь, выпуск, дата». Из них {summary['valid_quotes']} содержат пригодную условную номинальную котировку, {summary['quote_refusals']} оставляют цену UNKNOWN. До первого доступного якоря {ru_day(summary['first_anchor'])} этот слой отсутствует

Кассовое препятствие накопилось на {summary['cash_open_sessions']} строках пути. Условная котировка сохраняется на {summary['cash_and_quote_sessions']} строках с таким препятствием. Для {summary['cash_and_valuation_sessions']} из них установлены также база и коэффициент количества. Речь идет о {summary['affected_paths']} путях и {summary['extra_refusal_dates']} различных сессиях XNYS для {summary['affected_anchor_signals']} якорных сигналов. Из этих сессий {summary['affected_signal_session_dates']} совпадают с датами решений. Если считать только флаг текущего дня, пересечение с котировкой составляет {summary['same_day_flag_and_quote_sessions']} строк. Разница возникает после первого препятствия, пока отсутствует подтверждение погашения

| Единица подсчета ценового отказа | Раздельная проверка | Если кассовый пробел отменяет цену | Лишние отказы |
| --- | ---: | ---: | ---: |
| Сессия пути | {summary['quote_refusals']} | {summary['false_rule_refusal_sessions']} | {summary['cash_and_quote_sessions']} |
| Путь с хотя бы одним отказом | {summary['paths_with_quote_refusal']} | {summary['false_rule_refused_paths']} | {summary['new_refused_paths']} |
| Дата XNYS с хотя бы одним отказом | {summary['ordinary_refusal_dates']} | {summary['false_rule_refusal_dates']} | {summary['new_refusal_dates']} |

Например, для якоря {ru_day(month)} условная оценка известна при открытом денежном препятствии на {example['cash_and_valuation_sessions']} из {example['expected_sessions']} сессий пути. Котировка, состояние права и расходуемость остаются разными полями. Для назначения сохраняется статус события дня входа, сумма требования или выплата из него не выводится. На остальных сессиях состояние денежного препятствия обновляется только по пришедшим строкам этого якоря

В {summary['documented_splits']} назначениях документированное дробление изменяет коэффициент уже в первой сессии после якоря. Еще {summary['later_factor_changes']} изменений видны по последовательности допустимых коэффициентов позже. Они фиксируют изменение сохраненной единицы и сами по себе не датируют объявление дробления. Перенос единицы остается UNKNOWN после нарушения базы на {obstacles.get('UNIT_BASIS', 0)} путях, из них {entry_basis} случаев начинаются на назначении. Неопределенность базы охватывает {summary['basis_unknown_sessions']} сессий пути при {summary['same_day_basis_failure_sessions']} строках с прямым флагом. Записанный коэффициент при нарушенной базе для переноса не используется. Условную котировку возвращает ее собственный статус, а использование этой котировки для прежней позиции требует отдельно доказанной базы и коэффициента количества

Очередь R128 выделяет {obstacles.get('CASH', 0)} пути с кассовым препятствием, {obstacles.get('QUOTE', 0)} с отказом котировки и {obstacles.get('UNIT_BASIS', 0)} с потерей базы. Группы пересекаются. Денежной части нужны условия права, срок и свидетельство расчета. Ценовой части нужны котировка нужной сессии и доказанная единица. Для строгого применения нужны времена получения, статуса и версии. Физически отсеченный срез до {ru_day(PREFIX)} на {summary['physical_prefix']['sessions']} сессиях пути совпал с тем же префиксом полного прогона

Это ретроспективная диагностика S04 до 31.12.2021. Расходуемость, исполнение, торговый статус и историческое время появления данных UNKNOWN. Строгий допуск, проведение денег и торговые решения STOP
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("data", type=Path)
    args = parser.parse_args()
    if args.repo.resolve() != HERE.parents[4]:
        raise ValueError("Нужен корень частичной копии R127")
    try:
        data = audit(feed, args.data, feed.END)
        physical = audit(feed, args.data, PREFIX)
    except OSError:
        raise SystemExit("STOP: не читается разрешенный номинальный поток S04") from None
    summary = summarize(data, physical)
    prose = section(summary, data)
    monthly = [dict(anchor=a, entry_rows=c["entry_rows"], path_rows=c["path_rows"],
                    **{field: c[field] for field in COUNT_FIELDS})
               for a, c in sorted(data["monthly"].items())]
    by_first = [dict(obstacle=kind, first_reason=reason, first_month=month, paths=count)
                for (kind, reason, month), count in sorted(data["first_months"].items())]
    args.out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("monthly", monthly), ("first_obstacles", by_first), ("r128_queue", queue_rows(data))):
        write_csv(args.out / f"{name}.csv", rows)
    (args.out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    (args.out / "section.md").write_text(prose, encoding="utf-8")


if __name__ == "__main__":
    main()
