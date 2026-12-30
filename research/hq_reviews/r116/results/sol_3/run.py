"""Подготовка воспроизводимых таблиц Sol 3 по разрешенным проекциям R116"""

import csv
import gzip
import json
import sys
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from statistics import median

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from api import AFTER_WINDOW, DIVIDEND, economic_events, entitlement


FACT_STATES = (
    "RATE_AND_DUE", "AFTER_WINDOW", "AFTER_WINDOW_MISSING_RATE", "MISSING_RATE",
    "MISSING_DUE", "MISSING_BOTH",
)


def _csv_gz(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def _key(row):
    return row["date"], int(row["issue"])


def _index_paths(path_file, raw_events):
    wanted = {(issue, row["signal"]) for (_, issue), events in raw_events.items()
              for row in events}
    matched, first_session = {}, {}
    counts = Counter()
    previous = None
    for key, group in groupby(_csv_gz(path_file), key=_key):
        if previous is not None and key <= previous:
            raise ValueError(f"{key}: UNSORTED_PATH_SESSIONS")
        previous = key
        day, issue = key
        rows = list(group)
        signals = {row["signal"] for row in rows}
        if len(rows) not in (1, 2) or len(signals) != len(rows):
            raise ValueError(f"{key}: INVALID_PATH_MEMBERSHIP")
        counts["path_rows"] += len(rows)
        counts["issue_sessions"] += 1
        counts["shared_issue_sessions"] += len(rows) == 2
        counts["path_basis_failure_rows"] += sum(row["basis_failure"] == "1" for row in rows)
        counts["path_cash_failure_rows"] += sum(row["cash_failure"] == "1" for row in rows)

        for signal in signals:
            if (issue, signal) in wanted:
                first_session.setdefault((issue, signal), day)
        if key in raw_events:
            for event in raw_events[key]:
                signal = event["signal"]
                if signal not in signals or event["entry"] != str(int(
                    first_session[issue, signal] == day
                )):
                    raise ValueError(f"{key}/{signal}: EVENT_PATH_OR_ENTRY_MISMATCH")
            matched[key] = sorted(rows, key=lambda row: row["signal"])
    if raw_events.keys() != matched.keys():
        raise ValueError(f"EVENT_WITHOUT_PATH: {min(raw_events.keys() - matched.keys())}")
    return matched, dict(counts)


def _facts(rate, due):
    if due == AFTER_WINDOW:
        return "AFTER_WINDOW" if rate is not None else "AFTER_WINDOW_MISSING_RATE"
    if rate is None:
        return "MISSING_BOTH" if due is None else "MISSING_RATE"
    return "MISSING_DUE" if due is None else "RATE_AND_DUE"


def _lag(ex_date, due):
    if due is None or due == AFTER_WINDOW:
        return None
    return (date.fromisoformat(due) - date.fromisoformat(ex_date)).days


def _seam(event, path_rows, monetary):
    old_path, new_path = path_rows
    marks = [Fraction(row["old"]) for row in path_rows
             if row["quote"] == "OK" and row["basis_failure"] == "0" and row["old"]]
    denominator = marks[0] if len(marks) == 2 and marks[0] == marks[1] > 0 else None
    right = monetary["old_right"] if event.kind == DIVIDEND else None
    overstatement = right * (len(event.paths) - 1) if right is not None else None
    return {
        "issue": event.issue,
        "ex_date": event.session,
        "kind": event.kind,
        "source_status": event.status,
        "old_signal": old_path["signal"],
        "new_signal": new_path["signal"],
        "event_path_rows": len(event.paths),
        "event_factor": event.factor,
        "rate_usd_per_share": event.rate,
        "due": event.due,
        "right_usd_one_old_share": right,
        "right_usd_one_new_share": monetary["new_right"] if event.kind == DIVIDEND else None,
        "excess_usd_one_old_share": overstatement,
        "common_reference_usd_per_share": denominator,
        "excess_bp_of_reference": (
            10000 * overstatement / denominator
            if overstatement is not None and denominator is not None else None
        ),
        "free_delta_usd_from_right": monetary["free_delta"],
        "actual_cash_credit": "UNKNOWN",
    }


def _correction(event):
    return {
        "issue": event.issue,
        "ex_date": event.session,
        "signals": "|".join(signal for signal, _ in event.paths),
        "event_path_rows": len(event.paths),
        "source_status": event.status,
        "old_rate_usd_per_share": event.rate_before,
        "old_due": event.due_before,
        "rate_usd_per_share": event.rate,
        "due": event.due,
        "scheduled_lag_days": _lag(event.session, event.due),
        "actual_cash_credit": "UNKNOWN",
    }


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: "UNKNOWN" if value is None else value
                             for key, value in row.items()})


def analyze(event_file, path_file):
    raw_events = defaultdict(list)
    for row in _csv_gz(event_file):
        raw_events[_key(row)].append(row)
    if not raw_events:
        raise ValueError("EMPTY_EVENT_PANEL")
    actions = {key: economic_events(rows) for key, rows in raw_events.items()}
    path_index, counts = _index_paths(path_file, raw_events)
    facts_before, facts_after = Counter(), Counter()
    groups = defaultdict(Counter)
    corrections, seams = [], []
    for key in sorted(actions):
        shared = len(path_index[key]) == 2
        one_share = entitlement(raw_events[key], 1) if shared else None
        for event in actions[key]:
            if event.kind == DIVIDEND:
                before = _facts(event.rate_before, event.due_before)
                after = _facts(event.rate, event.due)
                facts_before[before] += 1
                facts_after[after] += 1
            else:
                before = after = "NONCASH"
            groups[(event.kind, event.status, before, after)].update({
                "economic_events": 1,
                "event_path_rows": len(event.paths),
                "shared_events": int(shared),
                "basis_failure_events": int(event.basis_failure),
                "cash_failure_events": int(event.cash_failure),
            })
            if event.corrected:
                corrections.append(_correction(event))
            if shared:
                seams.append(_seam(event, path_index[key], one_share))

    group_rows = [
        dict(kind=kind, source_status=status, facts_before=before, facts_after=after, **n)
        for (kind, status, before, after), n in sorted(groups.items())
    ]
    overstatements = [row for row in seams if row["event_path_rows"] > 1
                      and row["excess_usd_one_old_share"] is not None]
    lags = [row["scheduled_lag_days"] for row in corrections
            if row["scheduled_lag_days"] is not None]
    restored_rate = sum(row["old_rate_usd_per_share"] is None
                        and row["rate_usd_per_share"] is not None for row in corrections)
    restored_due = sum(row["old_due"] in (None, AFTER_WINDOW)
                       and row["due"] not in (None, AFTER_WINDOW) for row in corrections)
    restored_both = sum(row["old_rate_usd_per_share"] is None
                        and row["rate_usd_per_share"] is not None
                        and row["old_due"] in (None, AFTER_WINDOW)
                        and row["due"] not in (None, AFTER_WINDOW) for row in corrections)
    summary = {
        "status": "OK",
        "scope": "S04_US_DEVELOPMENT",
        "window_end": "2021-12-31",
        "path_panel": counts,
        "economic_events": sum(len(events) for events in actions.values()),
        "event_path_rows": sum(map(len, raw_events.values())),
        "monetary_economic_events": sum(facts_before.values()),
        "monetary_facts_before": {state: facts_before[state] for state in FACT_STATES},
        "monetary_facts_after": {state: facts_after[state] for state in FACT_STATES},
        "noncash_economic_events": sum(row["economic_events"] for row in group_rows
                                       if row["kind"] != DIVIDEND),
        "primary_distribution_events": sum(
            row["economic_events"] for row in group_rows
            if row["source_status"] == "primary_distribution_outside_simple_cash_ledger"
        ),
        "original_basis_failure_events": sum(row["basis_failure_events"] for row in group_rows),
        "original_cash_failure_events": sum(row["cash_failure_events"] for row in group_rows),
        "corrections": {
            "events": len(corrections),
            "event_path_rows": sum(row["event_path_rows"] for row in corrections),
            "issues": len({row["issue"] for row in corrections}),
            "restored_rate": restored_rate,
            "restored_calendar_due": restored_due,
            "restored_both": restored_both,
            "restored_only_rate": restored_rate - restored_both,
            "restored_only_calendar_due": restored_due - restored_both,
            "scheduled_lag_days": {
                "count": len(lags),
                "minimum": min(lags),
                "median": median(lags),
                "maximum": max(lags),
                "histogram": dict(Counter(lags)),
            },
            "calendar_due_crosses_year": sum(row["due"][:4] != row["ex_date"][:4]
                                             for row in corrections
                                             if row["scheduled_lag_days"] is not None),
        },
        "shared_sessions": {
            "economic_events": len(seams),
            "event_path_rows": sum(row["event_path_rows"] for row in seams),
            "monetary_economic_events": sum(row["kind"] == DIVIDEND for row in seams),
            "known_duplication_effect": len(overstatements),
            "known_duplication_effect_bp": sum(
                row["excess_bp_of_reference"] is not None for row in overstatements
            ),
            "min_excess_usd_per_share": min(row["excess_usd_one_old_share"] for row in overstatements),
            "median_excess_usd_per_share": median(
                row["excess_usd_one_old_share"] for row in overstatements
            ),
            "max_excess_usd_per_share": max(row["excess_usd_one_old_share"] for row in overstatements),
        },
        "actual_cash_credit": "UNKNOWN",
        "wide_market_event_linkage": "UNKNOWN",
        "market_execution": "STOP",
    }
    return summary, group_rows, corrections, seams


def _decimal(value, places):
    exact = Decimal(value.numerator) / Decimal(value.denominator)
    return format(exact, f".{places}f").replace(".", ",")


def _section(summary, corrections, seams):
    before, after = summary["monetary_facts_before"], summary["monetary_facts_after"]
    c = summary["corrections"]
    s = summary["shared_sessions"]
    lags = c["scheduled_lag_days"]
    example = max((row for row in seams if row["excess_bp_of_reference"] is not None),
                  key=lambda row: row["excess_usd_one_old_share"])
    earliest = min(corrections, key=lambda row: row["scheduled_lag_days"])
    restored_pct = _decimal(Fraction(100 * c["restored_both"], before["MISSING_BOTH"]), 2)
    return f"""### Денежное право при смене месячного пути

В панели разработки S04 с августа 2010 по декабрь 2021 года сопоставление {summary['event_path_rows']} строк дало {summary['economic_events']} отдельных событий. Экономическое событие определяется выпуском, датой возникновения права и типом. Два пути в одну сессию сохраняют ссылки на свои сигналы, но дают одну запись права при совпадающих данных о единице, ставке и сроке

| Состояние денежного события | До поправок | После поправок |
|---|---:|---:|
| Известны ставка и календарный срок | {before['RATE_AND_DUE']} | {after['RATE_AND_DUE']} |
| Ставка известна, срок после окна, точный день скрыт | {before['AFTER_WINDOW']} | {after['AFTER_WINDOW']} |
| Неизвестна только ставка, календарный срок известен | {before['MISSING_RATE']} | {after['MISSING_RATE']} |
| Неизвестен только срок, ставка известна | {before['MISSING_DUE']} | {after['MISSING_DUE']} |
| Неизвестны и ставка, и срок | {before['MISSING_BOTH']} | {after['MISSING_BOTH']} |

Документальные поправки восстановили оба факта по {c['issues']} выпускам и закрыли {c['restored_both']} пробел. Это {restored_pct}% от {before['MISSING_BOTH']} исходных событий без обоих фактов. Среди {summary['noncash_economic_events']} неденежных записей о событиях {summary['original_basis_failure_events']} сохранили исходный отказ по единице, включая {summary['primary_distribution_events']} отдельное распределение вне простого денежного учета. Исходные флаги остаются в таблице по причинам

Для исправленных событий договорный лаг составляет от {lags['minimum']} до {lags['maximum']} календарных дней, медиана {lags['median']} дней. В {c['calendar_due_crosses_year']} случаях срок приходится на следующий год. По выпуску {earliest['issue']} право от {earliest['ex_date']} составило {_decimal(earliest['rate_usd_per_share'], 2)} USD на акцию со сроком {earliest['due']}. Фактическое зачисление и момент доступности денег остаются UNKNOWN

На общих закрытиях из {s['event_path_rows']} строк получено {s['economic_events']} событий. Для {s['known_duplication_effect']} из {s['monetary_economic_events']} денежных событий известна сумма завышения при начислении по обеим строкам. Медианное завышение составляет {_decimal(Fraction(s['median_excess_usd_per_share']), 2)} USD на акцию. Для {s['known_duplication_effect_bp']} событий есть также единая положительная исходная отметка в двух путях. Например, {example['ex_date']} по выпуску {example['issue']} на одну старую акцию приходится {_decimal(example['right_usd_one_old_share'], 2)} USD со сроком {example['due']}, даже если эту акцию продать на закрытии. На новую акцию с этого же закрытия начисляется 0 USD. Двойной учет завысил бы требование на {_decimal(example['excess_usd_one_old_share'], 2)} USD, или на {_decimal(example['excess_bp_of_reference'], 2)} б.п. от общей отметки {_decimal(example['common_reference_usd_per_share'], 2)} USD за акцию. Начисление само дает 0 USD прироста доступной кассы

Вывод относится к наблюдаемым событиям ограниченной панели S04. Остатки держателей и полнота событий неизвестны. Для переноса на широкий рынок США остается установить датированную связь выпусков с преобразованиями и выплатами. Готовность 25-летнего счета этим расчетом не установлена
"""


def main(repo_root, output):
    shared = repo_root / "research/hq_reviews/r116/shared"
    summary, groups, corrections, seams = analyze(
        shared / "events.csv.gz", shared / "paths.csv.gz"
    )
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(
        json.dumps(summary, default=str, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    _write_csv(output / "status_counts.csv", groups)
    _write_csv(output / "corrections.csv", corrections)
    _write_csv(output / "shared_sessions.csv", seams)
    (output / "section.md").write_text(_section(summary, corrections, seams), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py REPO_ROOT OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
