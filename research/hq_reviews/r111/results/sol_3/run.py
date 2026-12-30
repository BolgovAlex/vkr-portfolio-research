"""Ретроспективная проверка слоя S04 на зафиксированном составе R111."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from hashlib import file_digest
from itertools import groupby
import json
from pathlib import Path
import sys

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from holder import (
    CASH_SUPPORTED, EVENT_FIELDS, PATH_FIELDS, STATUSES, classify, identity, iso_date, path_problems, whole_count,
)

INPUT_REVISION = "e4ef315845dd35e0022ed38513f1b0aadba83970"
PREFIX = Path("research/hq_reviews/r111")
MANIFEST_HASH = "9b7a5fcc48da6804803079478b67bd1ad2bf84f5adb5225f7ed64e52fd5e6d36"
CALENDAR_FIELDS = (
    "t", "month", "return_month", "signal", "cutoff", "status", "price7", "price2", "market", "full", "overlap"
)
MEMBER_FIELDS = ("t", "group", "slot", "key")
GROUPS = ("FIRST", "LAST")
SCOPES = (*GROUPS, "UNION")
EVENT_COUNTS = ("events", "cash_failure", "basis_failure")
HOLDER_FIELDS = ("t", "group", *(status.lower() for status in STATUSES), *EVENT_COUNTS)
COVERAGE_GATES = ("complete", "complete_no_unresolved", "complete_plan_by_end")
REASONS = (
    "NO_SOURCE", "EVENTS", "VALUATION", "EVENTS_AND_VALUATION", "QUARANTINE",
    "EVENTS_AND_QUARANTINE", "VALUATION_AND_QUARANTINE", "EVENTS_AND_VALUATION_AND_QUARANTINE",
    "RIGHT_BOUNDARY",
)
TIMING_STATUSES = ("ON_OR_BEFORE_END", "AFTER_END", "PAYABLE_UNKNOWN", "PATH_END_UNKNOWN")
SCOPE = {
    "data": "US_DEVELOPMENT",
    "base_filter": "R111_FIXED_MEMBERS",
    "market_execution": "STOP",
    "real_entitlement_and_spendable_cash": "UNKNOWN",
    "market_years_added": 0,
}


class InputMissing(ValueError):
    """Нет целой строки обязательной сетки или файла."""


def sha256(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def verify_inputs(repo):
    manifest = repo / PREFIX / "sol_3.sha256"
    if sha256(manifest) != MANIFEST_HASH:
        raise ValueError("изменился хеш sol_3.sha256")
    granted = {name: digest for digest, name in (
        line.split() for line in manifest.read_text(encoding="utf-8").splitlines()
    )}
    inputs = {}
    for entry in ("sol_3-paths.txt", "frame/calendar.csv", "frame/members.csv", "shared/paths.csv", "shared/events.csv"):
        relative = PREFIX / entry
        digest = sha256(repo / relative)
        if digest != granted[str(relative)]:
            raise ValueError(f"изменился хеш входа {entry}")
        inputs[entry] = digest
    return {"revision": INPUT_REVISION, "manifest_sha256": MANIFEST_HASH, "sha256": inputs}


def read_rows(path, fields):
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(fields):
            raise ValueError(f"{path.name} - нарушена схема полей")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path.name} - неверное число полей в строке {reader.line_num}")
            yield row


def load_calendar(base):
    calendar = {}
    for row in read_rows(base / "frame/calendar.csv", CALENDAR_FIELDS):
        t = int(row["t"])
        if t in calendar or not 300 <= t <= 599:
            raise ValueError(f"calendar.csv - неверный или повторный t {t}")
        if row["status"] == "READY":
            iso_date(row["signal"], "signal")
        calendar[t] = row
    if len(calendar) != 300:
        raise InputMissing("нет полной сетки calendar.csv")
    return calendar


def load_members(base, calendar):
    membership = defaultdict(dict)
    for row in read_rows(base / "frame/members.csv", MEMBER_FIELDS):
        t, key = identity(row)
        group, slot = row["group"], int(row["slot"])
        if t not in calendar or calendar[t]["status"] != "READY" or group not in GROUPS:
            raise ValueError(f"members.csv - ключ вне фиксированных групп {(t, group, key)}")
        slots = membership[t, group]
        if slot in slots or key in slots.values() or not 0 <= slot < 16:
            raise ValueError(f"members.csv - неверный или повторный слот {(t, group, slot, key)}")
        slots[slot] = key
    members = {}
    for t in sorted(calendar):
        if calendar[t]["status"] != "READY":
            continue
        for group in GROUPS:
            slots = membership[t, group]
            if len(slots) != 16:
                raise InputMissing(f"members.csv - неполный состав {(t, group)}")
            members[t, group] = set(slots.values())
        first, last = (members[t, group] for group in GROUPS)
        if len(first & last) != int(calendar[t]["overlap"]):
            raise ValueError(f"members.csv - не сходится пересечение {t}")
        members[t, "UNION"] = first | last
    return members


def load_holder_layer(base, membership):
    valid = {(t, key) for (t, group), members in membership.items() if group == "UNION" for key in members}
    paths, events = {}, defaultdict(list)
    for row in read_rows(base / "shared/paths.csv", PATH_FIELDS):
        index = identity(row)
        if index not in valid or index in paths:
            raise ValueError(f"paths.csv - чужой или повторный ключ {index}")
        paths[index] = row
    for row in read_rows(base / "shared/events.csv", EVENT_FIELDS):
        index = identity(row)
        if index not in valid:
            raise ValueError(f"events.csv - строка вне выбранного состава {index}")
        events[index].append(row)
    for rows in events.values():
        rows.sort(key=lambda row: (row["date"], row["event_type"], row["event_status"], row["payable_on"]))
    return paths, events


def reason(status, path):
    if status == "NO_LAYER":
        return "NO_SOURCE"
    if status == "CENSORED":
        return "RIGHT_BOUNDARY"
    if status == "COMPLETE":
        return None
    event_problem, valuation_problem = path_problems(path)
    reasons = []
    if event_problem:
        reasons.append("EVENTS")
    if valuation_problem:
        reasons.append("VALUATION")
    if path["label_quarantine"] == "1":
        reasons.append("QUARANTINE")
    return "_AND_".join(reasons)


def schedule_status(payable, end):
    if payable is None:
        return "PAYABLE_UNKNOWN"
    if end is None:
        return "PATH_END_UNKNOWN"
    return "AFTER_END" if payable > end else "ON_OR_BEFORE_END"


def describe_key(t, key, groups, calendar, path, events):
    try:
        status = classify(path, events)
    except ValueError as error:
        raise ValueError(f"ошибка S04 для {(t, key)} - {error}") from error
    entry = path["entry"] if path else None
    end_text = (path["end"] or None) if path is not None else None
    end = iso_date(end_text, "end") if end_text is not None else None
    timing, event_rows = Counter(), []
    unresolved_rows, missing_cash_deadlines = 0, 0
    for event in events:
        payable = iso_date(event["payable_on"], "payable_on", optional=True)
        event_timing = schedule_status(payable, end)
        timing[event_timing] += 1
        unresolved_rows += event["cash_failure"] == "1" or event["basis_failure"] == "1"
        cash_event = (
            event["event_type"] == "dividends"
            or event["cash_failure"] == "1"
            or event["event_status"] == CASH_SUPPORTED
        )
        missing_cash_deadlines += cash_event and payable is None
        event_rows.append({
            **event, "t": t, "signal_month": calendar["month"],
            "groups": groups, "holder_status": status, "entry": entry, "end": end_text,
            "timing_status": event_timing, "events_on_key": len(events),
        })
    no_unresolved = status == "COMPLETE" and unresolved_rows == 0
    by_end = no_unresolved and missing_cash_deadlines == 0 and timing["AFTER_END"] == 0
    key_row = {
        "t": t, "key": key, "signal_month": calendar["month"], "return_month": calendar["return_month"],
        "groups": groups, "status": status, "reason": reason(status, path),
        "entry": entry, "end": end_text, "source_status": path["path_status"] if path else None,
        "quote_status": path["quote_status"] if path else None,
        "entry_event_status": path["entry_event_status"] if path else None,
        "unpriced_days": whole_count(path["unpriced_days"], "unpriced_days") if path else None,
        "blocked_events": whole_count(path["blocked_events"], "blocked_events") if path else None,
        "label_quarantine": int(path["label_quarantine"]) if path else None,
        "events": len(events),
        "cash_failure": sum(row["cash_failure"] == "1" for row in events),
        "basis_failure": sum(row["basis_failure"] == "1" for row in events),
        "unresolved_rows": unresolved_rows, "missing_cash_deadlines": missing_cash_deadlines,
        **{f"timing_{kind.lower()}": timing[kind] for kind in TIMING_STATUSES},
        "complete_no_unresolved": int(no_unresolved), "complete_plan_by_end": int(by_end),
    }
    return key_row, event_rows


def tally(rows):
    statuses = Counter(row["status"] for row in rows)
    reasons = Counter(row["reason"] for row in rows)
    return {
        "members": len(rows),
        **{status.lower(): statuses[status] for status in STATUSES},
        **{field: sum(row[field] for row in rows) for field in EVENT_COUNTS},
        "complete_no_unresolved": sum(row["complete_no_unresolved"] for row in rows),
        "complete_plan_by_end": sum(row["complete_plan_by_end"] for row in rows),
        **{f"gap_{tag.lower()}": reasons[tag] for tag in REASONS},
    }


def coverage_runs(coverage):
    for group in SCOPES:
        baseline = [row for row in coverage if row["group"] == group]
        for field in COVERAGE_GATES:
            whole_slice = [row for row in baseline if row[field] == row["members"]]
            for _, sequence in groupby(enumerate(whole_slice), key=lambda pair: pair[1]["t"] - pair[0]):
                span = [row for _, row in sequence]
                first, last = span[0], span[-1]
                yield {
                    "group": group, "criterion": field, "start_t": first["t"], "end_t": last["t"],
                    "first_signal_month": first["signal_month"], "last_signal_month": last["signal_month"],
                    "first_return_month": first["return_month"], "last_return_month": last["return_month"],
                    "months": len(span),
                }


def analyze(calendar, members, paths, events):
    keys, event_rows, coverage = {}, [], []
    for (t, group), selected in members.items():
        if group != "UNION":
            continue
        for key in sorted(selected):
            groups = "|".join(group for group in GROUPS if key in members[t, group])
            row, detailed_events = describe_key(
                t, key, groups, calendar[t], paths.get((t, key)), events.get((t, key), []),
            )
            keys[t, key] = row
            event_rows.extend(detailed_events)
    for (t, group), selected in members.items():
        rows = [keys[t, key] for key in sorted(selected)]
        coverage.append({
            "t": t, "group": group, "signal_month": calendar[t]["month"],
            "return_month": calendar[t]["return_month"], **tally(rows),
        })
    return {
        "holder": [{field: row[field] for field in HOLDER_FIELDS} for row in coverage if row["group"] in GROUPS],
        "holder_keys": list(keys.values()), "coverage": coverage,
        "runs": list(coverage_runs(coverage)), "event_timing": event_rows,
    }


def scope_summary(group, tables):
    rows = [row for row in tables["coverage"] if row["group"] == group]
    with_layer = [row for row in rows if row["no_layer"] < row["members"]]
    first = with_layer[0] if with_layer else None
    before_layer = [row for row in rows if first is None or row["t"] < first["t"]]
    no_layer_before = sum(row["no_layer"] for row in before_layer)
    totals = {
        field: sum(row[field] for row in rows)
        for field in ("members", *(status.lower() for status in STATUSES), *EVENT_COUNTS, *COVERAGE_GATES[1:])
    }
    return {
        **totals,
        "dates": len(rows), "dates_with_layer": len(with_layer),
        "first_layer_t": first["t"] if first else None,
        "first_layer_signal_month": first["signal_month"] if first else None,
        "dates_before_layer": len(before_layer), "dates_from_layer_start": len(rows) - len(before_layer),
        "no_layer_before_start": no_layer_before, "no_layer_from_start": totals["no_layer"] - no_layer_before,
        "members_from_layer_start": totals["members"] - sum(row["members"] for row in before_layer),
        "whole_dates": {field: sum(row[field] == row["members"] for row in rows) for field in COVERAGE_GATES},
        "whole_date_runs": [run for run in tables["runs"] if run["group"] == group],
        "gap_dates": {
            tag: sum(row[f"gap_{tag.lower()}"] > 0 for row in rows) for tag in REASONS
        },
    }


def summarize(calendar, tables, inputs):
    key_rows, event_rows = tables["holder_keys"], tables["event_timing"]
    totals = tally(key_rows)
    if sum(totals[status.lower()] for status in STATUSES) != totals["members"]:
        raise ValueError("не сходится число классифицированных ключей")
    if sum(totals[f"gap_{tag.lower()}"] for tag in REASONS) != totals["members"] - totals["complete"]:
        raise ValueError("не сходятся причины разрывов")
    if totals["events"] != len(event_rows):
        raise ValueError("не сходится число строк событий")
    timing = Counter(row["timing_status"] for row in event_rows)
    late_by_status = Counter(row["holder_status"] for row in event_rows if row["timing_status"] == "AFTER_END")
    multi = [row for row in key_rows if row["events"] > 1]
    model_example = next(
        row for row in event_rows
        if row["t"] == 463 and row["key"] == "A4ea026aaeeeb9da6"
    )
    first_multi = multi[0]
    return {
        "status": "OK", "scope": SCOPE, "runtime": "CPython 3.13", "inputs": inputs,
        "calendar": {"signals": len(calendar), "statuses": dict(sorted(Counter(
            row["status"] for row in calendar.values()
        ).items()))},
        "membership": {
            "rows_first_and_last": sum(row["members"] for row in tables["coverage"] if row["group"] in GROUPS),
            "unique_key_dates": totals["members"], "dates_with_overlap": sum(
                int(row["overlap"]) > 0 for row in calendar.values() if row["status"] == "READY"
            ),
        },
        "coverage": {group: scope_summary(group, tables) for group in SCOPES},
        "unique_gap_reasons": {tag: totals[f"gap_{tag.lower()}"] for tag in REASONS},
        "events": {
            "rows": len(event_rows), "key_dates_with_events": sum(row["events"] > 0 for row in key_rows),
            "cash_failure": totals["cash_failure"], "basis_failure": totals["basis_failure"],
            "unresolved_key_dates": sum(row["unresolved_rows"] > 0 for row in key_rows),
            "multiple_event_keys": len(multi), "dates_with_multiple_event_keys": len({row["t"] for row in multi}),
            "rows_on_multiple_event_keys": sum(row["events"] for row in multi),
            "censored_keys_with_unresolved_events": sum(
                row["status"] == "CENSORED" and row["unresolved_rows"] > 0 for row in key_rows
            ),
            "timing_rows": {kind: timing[kind] for kind in TIMING_STATUSES},
            "payable_missing_by_type": dict(sorted(Counter(
                row["event_type"] for row in event_rows if row["timing_status"] == "PAYABLE_UNKNOWN"
            ).items())),
            "late_rows_by_status": {status: late_by_status[status] for status in STATUSES},
            "complete_with_late_plan": sum(
                row["status"] == "COMPLETE" and row["timing_after_end"] > 0 for row in key_rows
            ),
        },
        "examples": {
            "boundaries_and_late_payment": {
                **model_example, "s03_signal": calendar[463]["signal"], "s03_next_signal": calendar[464]["signal"],
            },
            "multiple_events": {
                **first_multi, "detail": [
                    event for event in event_rows
                    if (event["t"], event["key"]) == (first_multi["t"], first_multi["key"])
                ],
            },
            "right_boundary": next(row for row in tables["coverage"] if row["t"] == 599 and row["group"] == "UNION"),
        },
    }


def count_label(number):
    return f"{number:,}".replace(",", " ")


def percent(count, total):
    return f"{Decimal(count) * 100 / total:.2f}".replace(".", ",")


def month_runs(summary, group):
    runs = [
        row for row in summary["coverage"][group]["whole_date_runs"] if row["criterion"] == "complete"
    ]
    return ", ".join(
        run["first_signal_month"] if run["months"] == 1
        else f"{run['first_signal_month']} - {run['last_signal_month']}"
        for run in runs
    )


def build_section(summary):
    scope = summary["coverage"]["UNION"]
    dates = summary["calendar"]
    events = summary["events"]
    timing = events["timing_rows"]
    gaps = summary["unique_gap_reasons"]
    late = summary["examples"]["boundaries_and_late_payment"]
    multi = summary["examples"]["multiple_events"]
    edge = summary["examples"]["right_boundary"]
    first = month_runs(summary, "FIRST")
    last = month_runs(summary, "LAST")
    coverage_rows = []
    for group, row in summary["coverage"].items():
        name = "Объединение" if group == "UNION" else group
        whole = row["whole_dates"]
        coverage_rows.append(
            f"| {name} | {count_label(row['members'])} | "
            f"{count_label(row['complete'])} | {count_label(row['complete_no_unresolved'])} | "
            f"{count_label(row['complete_plan_by_end'])} | "
            f"{whole['complete']} / {whole['complete_no_unresolved']} / {whole['complete_plan_by_end']} |"
        )
    coverage_grid = "\n".join(coverage_rows)

    return f"""## Как часто ценовая матрица сопровождается условным путем владельца

Сопоставление выполнено после фиксации составов FIRST и LAST. Для {dates['signals']} нужных сигналов штаб получил матрицы на {dates['statuses']['READY']} датах. По двум срезам это {count_label(summary['membership']['rows_first_and_last'])} строк состава. На первой дате девять выпусков попали в оба среза. В знаменателе общего покрытия каждая пара «сигнал и выпуск» учитывается один раз. Размер объединения {count_label(scope['members'])}. Повтор одного выпуска на разных сигналах сохраняет отдельные описания пути. Даты перекрывающихся ценовых окон относятся к одному архиву разработки [Покрытие по сигналам](coverage.csv)

Запись S04 присутствует у {count_label(scope['members'] - scope['no_layer'])} пар из {count_label(scope['members'])}, или {percent(scope['members'] - scope['no_layer'], scope['members'])}%. Полный условный путь без карантина найден у {count_label(scope['complete'])}, или {percent(scope['complete'], scope['members'])}%. В проекции первые записи S04 относятся к сигналу {scope['first_layer_signal_month']}. Среди выбранных дат {scope['dates_before_layer']} предшествуют этому началу и {scope['dates_from_layer_start']} приходятся на начало и весь оставшийся период. Отсутствие источника дает {count_label(scope['no_layer_before_start'])} пропусков до начала слоя и еще {count_label(scope['no_layer_from_start'])} после его появления. Среди {count_label(scope['members_from_layer_start'])} пар с первого месяца слоя полны {percent(scope['complete'], scope['members_from_layer_start'])}%

Из {scope['incomplete']} неполных путей только события объясняют {gaps['EVENTS']} разрыва, только оценки {gaps['VALUATION']}, обе причины {gaps['EVENTS_AND_VALUATION']}. Карантина в выданных строках нет. На сигнале {edge['signal_month']} для {edge['censored']} выпусков путь цензурирован на правой границе, по остальным {edge['no_layer']} слой отсутствует. У {events['censored_keys_with_unresolved_events']} цензурированных путей также есть неразрешенные события. Код цензурирования сохраняет границу наблюдения [Строки по выпускам](holder_keys.csv)

| Срез | Пар «сигнал и выпуск» | Полный путь | Полный без флагов событий | Полный со сроками не позже конца | Полных дат по трем условиям |
| --- | ---: | ---: | ---: | ---: | ---: |
{coverage_grid}

Последовательности полных сигналов у FIRST приходятся на {first}. У LAST это {last}, по пять месяцев каждая. Для всего объединения полных дат нет. Требование отсутствия флагов суммы, срока и основания в выданных строках сохраняет те же даты и пары. При дополнительном условии, что все указанные сроки укладываются в путь и сроки денежных событий известны, остается {count_label(scope['complete_plan_by_end'])} из {count_label(scope['members'])} пар, или {percent(scope['complete_plan_by_end'], scope['members'])}%. Число дат с выполнением всех трех условий для целого среза из 16 выпусков падает до нуля. Проверка описывает известные записи событий, полнота выплат требует отдельного свидетельства [Последовательности](runs.csv)

В таблице событий {count_label(events['rows'])} строки по {count_label(events['key_dates_with_events'])} парам. В {events['cash_failure']} строках отмечена проблема суммы или срока, в {events['basis_failure']} проблема основания. Из строк с известной датой и известным концом пути {timing['ON_OR_BEFORE_END']} имеют срок в день конца или раньше, {timing['AFTER_END']} позже. Из поздних строк {events['late_rows_by_status']['COMPLETE']} относятся к полным путям. Еще у {timing['PATH_END_UNKNOWN']} строк дата известна при отсутствующем конце пути, у {timing['PAYABLE_UNKNOWN']} плановая дата пуста. У {events['multiple_event_keys']} пар по два события. У {multi['key']} на сигнале {multi['signal_month']} это дробление от {multi['detail'][0]['date']} с проблемой основания и дивиденд от {multi['detail'][1]['date']} с проблемой суммы или срока. Перенос или взаимозачет между такими строками по этим данным не установлен [События и сроки](event_timing.csv)

У {late['key']} на сигнале {late['signal_month']} календарь ценовой метки S03 дает границы {late['s03_signal']} и {late['s03_next_signal']}. Условный путь S04 идет с {late['entry']} до {late['end']}. По событию от {late['date']} указан срок {late['payable_on']}, позже конца пути. Скорректированный ценовой прокси описывает изменение цены по календарю S03. Условный путь описывает доступные в S04 оценки и события владельца. Подтверждение фактического остатка денег потребовало бы позиции, проводки и даты зачисления. По этой описи расходуемая касса, выплаченная сумма и реальная применимость к брокерскому счету остаются UNKNOWN
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    try:
        inputs = verify_inputs(args.repo)
        base = args.repo / PREFIX
        calendar = load_calendar(base)
        members = load_members(base, calendar)
        tables = analyze(calendar, members, *load_holder_layer(base, members))
        summary = summarize(calendar, tables, inputs)
        section = build_section(summary)
    except (OSError, ValueError, csv.Error) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, InputMissing)) else "STOP"
        if isinstance(error, OSError):
            message = "вход недоступен" if status == "UNKNOWN" else "ошибка чтения входа"
        else:
            message = str(error)
        write_json(args.output / "summary.json", {
            "status": status, "reason": message, "scope": SCOPE, "input_revision": INPUT_REVISION,
        })
        (args.output / "section.md").write_text(f"{status} - {message}\n", encoding="utf-8")
        print(f"{status} - {message}", file=sys.stderr)
        return 2
    for name, rows in tables.items():
        write_csv(args.output / f"{name}.csv", rows)
    (args.output / "section.md").write_text(section, encoding="utf-8")
    write_json(args.output / "summary.json", summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
