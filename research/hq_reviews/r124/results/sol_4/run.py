"""Применить enrich к историческим срезам S03 и сохранить трассы R124."""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import FIELDS, PRIORITY, UNKNOWN, _conflict, enrich

CYCLE = Path("research/hq_reviews/r124")
BASE = "114dcdf53a891c2d0795091e985fd3c07a99e99f"
START = "1990-01-31"
SIGNAL = "1996-12-31"
LAST_SIGNAL = "2021-11-30"
LAST = "2021-12-31"
HISTORY = "PREHISTORY"
DECISIONS = "DECISIONS"
AFTER = "AFTER_DECISIONS"
ORIGINS = ("base", *PRIORITY, UNKNOWN)
EXAMPLES = {
    ("1991-11-29", "AAPL"): "AAPL_HISTORY",
    ("1996-12-31", "AAMRQ-201312"): "AAMRQ_FIRST_SIGNAL",
}


def _load_tape(root):
    spec = spec_from_file_location("_r124_input_tape", root / CYCLE / "tape.py")
    if spec is None or spec.loader is None:
        raise ImportError("R124: не найден tape.py")
    tape = module_from_spec(spec)
    spec.loader.exec_module(tape)
    return tape


def _phase(day):
    if day < SIGNAL:
        return HISTORY
    return DECISIONS if day <= LAST_SIGNAL else AFTER


def _calendar(tape):
    days = tape.dates(LAST)
    months = [int(day[:4]) * 12 + int(day[5:7]) for day in days]
    if len(days) != 384 or days[0] != START or days[-1] != LAST or any(b - a != 1 for a, b in zip(months, months[1:])):
        raise ValueError("STOP календарь не содержит 384 последовательных закрытия")
    prefix = tape.dates(SIGNAL)
    window = prefix[-62:-2]
    if prefix[-1] != SIGNAL or len(window) != 60 or (window[0], window[-1]) != ("1991-11-29", "1996-10-31"):
        raise ValueError("STOP границы первого окна не совпадают с контрактом R124")
    return days, set(window)


def _month(day, base, extra, labels, first_window):
    repaired = enrich(base, extra)
    original = {row["ticker"]: row for row in base}
    field_sources = {field: Counter() for field in FIELDS}
    outcomes = Counter()
    changes = []
    for row in repaired:
        ticker = row["ticker"]
        before = original[ticker]
        sources = row["sources"]
        for field in FIELDS:
            field_sources[field][sources[field]] += 1
        before_full = all(val is not None for val in before["values"].values())
        missing_after = sum(val is None for val in row["values"].values())
        outcomes["before_full"] += before_full
        outcomes["after_full"] += missing_after == 0
        outcomes["after_empty"] += missing_after == len(FIELDS)
        used = {name for name in sources.values() if name in PRIORITY}
        names = []
        if (day, ticker) in EXAMPLES:
            names.append(EXAMPLES[day, ticker])
        if used:
            outcomes["rows_with_updates"] += 1
            outcomes["updated_but_incomplete"] += missing_after > 0
            if missing_after:
                names.append("FIRST_PARTIAL")
            elif not before_full:
                names.extend(f"FIRST_COMPLETE_WITH_{name}" for name in PRIORITY if name in used)
                if len(used) == 1:
                    names.extend(f"FIRST_COMPLETE_ONLY_{name}" for name in PRIORITY if name in used)
                if day in first_window:
                    names.extend(f"WINDOW_FIRST_COMPLETE_WITH_{name}" for name in PRIORITY if name in used)
            if day == SIGNAL:
                changes.extend({
                    "day": day, "ticker": ticker, "field": field, "before": before["values"][field],
                    "after": row["values"][field], "source": sources[field], "unknown_fields_after": missing_after,
                } for field in FIELDS if sources[field] in PRIORITY)
        for label in names:
            labels.setdefault(label, (before, row))
    identities = defaultdict(list)
    for row in extra:
        identities[row["ticker"]].append(row)
    totals = {name: sum(counts[name] for counts in field_sources.values()) for name in ORIGINS}
    monthly = {
        "day": day, "phase": _phase(day), "rows": len(base),
        "before_full": outcomes["before_full"], "after_full": outcomes["after_full"],
        "new_full": outcomes["after_full"] - outcomes["before_full"],
        "after_partial": len(base) - outcomes["after_full"] - outcomes["after_empty"],
        "after_empty": outcomes["after_empty"], "rows_with_updates": outcomes["rows_with_updates"],
        "updated_but_incomplete": outcomes["updated_but_incomplete"],
        "restored_fields": sum(totals[name] for name in PRIORITY), "unknown_fields_after": totals[UNKNOWN],
        "blocked_id_conflicts": sum(_conflict(items) for items in identities.values()),
        **{f"{name}_fields": totals[name] for name in PRIORITY},
    }
    return monthly, field_sources, changes


def _tables(labels):
    labels_by_key = defaultdict(list)
    pairs = {}
    for label, (before, row) in labels.items():
        key = row["day"], row["ticker"]
        labels_by_key[key].append(label)
        pairs[key] = before, row
    cases, details = [], []
    for (day, ticker), (before, row) in sorted(pairs.items()):
        prior_missing = [field for field in FIELDS if before["values"][field] is None]
        now_missing = [field for field in FIELDS if row["values"][field] is None]
        tags = "|".join(sorted(labels_by_key[day, ticker]))
        cases.append({
            "day": day, "ticker": ticker, "examples": tags, "observed": row["observed"],
            "missing_before": "|".join(prior_missing), "missing_after": "|".join(now_missing),
            "restored_fields": len(prior_missing) - len(now_missing),
        })
        details.extend({
            "day": day, "ticker": ticker, "field": field,
            "before": before["values"][field], "after": row["values"][field], "source": row["sources"][field],
        } for field in FIELDS)
    return cases, details


def _group(rows):
    return {
        "months": len(rows),
        **{key: sum(row[key] for row in rows) for key in rows[0] if key not in ("day", "phase")},
    }


def _summarize(root, monthly, window, labels):
    window_rows = [row for row in monthly if row["day"] in window]
    return {
        "base_sha": BASE, "input_manifest_sha256": sha256((root / CYCLE / "sol_4.sha256").read_bytes()).hexdigest(),
        "all_months": _group(monthly),
        "decision_dates": [SIGNAL, LAST_SIGNAL],
        "first_window_dates": [min(window), max(window)],
        "first_window": _group(window_rows),
        "first_decision": next(row for row in monthly if row["day"] == SIGNAL),
        "phases": {phase: _group([row for row in monthly if row["phase"] == phase]) for phase in (HISTORY, DECISIONS, AFTER)},
        "example_keys": {label: [row["day"], row["ticker"]] for label, (_, row) in sorted(labels.items())},
        "historical_availability": UNKNOWN,
        "historical_execution": UNKNOWN,
        "use_as_verified_trading_signals": "STOP",
        "wide_market": UNKNOWN,
    }


def _number(value):
    return f"{value:,}".replace(",", " ")


def _trace_changes(pair):
    before, row = pair
    return ", ".join(
        f"{field} = {row['values'][field]} ({row['sources'][field]})"
        for field in FIELDS if before["values"][field] is None and row["values"][field] is not None
    )


def section(summary, labels, first_changes):
    window, first = (summary[name] for name in ("first_window", "first_decision"))
    all_months = summary["all_months"]
    aapl = labels["AAPL_HISTORY"]
    aamrq = labels["AAMRQ_FIRST_SIGNAL"]
    partial = labels["FIRST_PARTIAL"]
    changed = Counter(row["field"] for row in first_changes)
    first_fields = ", ".join(f"{field} ({changed[field]})" for field in FIELDS if changed[field])
    lines = [
        "# Восстановление признаков S03 на архивном составе США",
        "",
        f"На {_number(all_months['rows'])} строках {all_months['months']} срезов число полных выросло с "
        f"{_number(all_months['before_full'])} до {_number(all_months['after_full'])}. Восстановлено "
        f"{_number(all_months['restored_fields'])} полей. Из них {_number(all_months['early_fields'])} пришли "
        f"из early, {_number(all_months['verified_fields'])} из verified и {_number(all_months['yahoo_fields'])} "
        "из yahoo. Каждый знаменатель включает исходные архивные метки с неполными признаками",
        "",
        "При пустом поле используется первое пригодное значение в порядке early, verified, yahoo. "
        "Для восьми полей скорректированных закрытий verified и yahoo требуется сопоставление по 253 сессиям, "
        "для ATR по 64 сессиям. Известные исходные числа, логический признак архивного закрытия и метки "
        "сохраняются. Результат несет источник каждого поля",
        "",
        "## Первое окно и первый сигнал",
        "",
        "| Период | Строки | Полные до | Полные после | Вновь полные | Исправленные поля |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        f"| 60 месяцев, 29.11.1991-31.10.1996 | {_number(window['rows'])} | {_number(window['before_full'])} "
        f"| {_number(window['after_full'])} | {_number(window['new_full'])} | {_number(window['restored_fields'])} |",
        f"| Сигнал 31.12.1996 | {first['rows']} | {first['before_full']} | {first['after_full']} "
        f"| {first['new_full']} | {first['restored_fields']} |",
        "",
        f"На AAPL в первой дате окна early восстановил три пустых поля. {_trace_changes(aapl)}. Строка стала полной",
        "",
        f"На AAMRQ-201312 в первом сигнале {_trace_changes(aamrq)}. Поля relative_volume_20 и atr_14_pct остались "
        f"UNKNOWN. В этот день новые значения появились в {first['rows_with_updates']} строках, и все они "
        f"остались неполными. Изменения по полям включают {first_fields}. Точные значения сохранены по каждой из {first['restored_fields']} ячеек",
        "",
        "## Трассы трех поставок",
        "",
        "| Источник | Первый полностью восстановленный ключ с участием источника | Первый ключ за счет одного источника |",
        "| --- | --- | --- |",
    ]
    for name in PRIORITY:
        pair = labels.get(f"FIRST_COMPLETE_WITH_{name}")
        only = labels.get(f"FIRST_COMPLETE_ONLY_{name}")
        key = f"{pair[1]['day']} {pair[1]['ticker']}" if pair else UNKNOWN
        exclusive = f"{only[1]['day']} {only[1]['ticker']}" if only else UNKNOWN
        lines.append(f"| {name} | {key} | {exclusive} |")
    missing = ", ".join(field for field in FIELDS if partial[1]["values"][field] is None)
    lines.extend([
        "",
        f"На {partial[1]['ticker']} {partial[1]['day']} ранняя поставка дала {_trace_changes(partial)}. "
        f"Поле {missing} осталось UNKNOWN. У полных и частично исправленных примеров в трассе сохранены исходное "
        "число, результат и источник для всех 11 полей",
        "",
        "Декабрь 2021 прочитан отдельным срезом AFTER_DECISIONS. В программу подано по одному месяцу, последняя "
        "дата решений 30.11.2021. Результат ретроспективный, фактическая доступность версии в момент сигнала и "
        "исполнение остаются UNKNOWN. Применение как подтвержденных торговых сигналов STOP. Полный широкий рынок этой выборкой не установлен",
        "",
        "[Месяцы](monthly.csv), [поля по источникам](monthly_fields.csv), [первое окно и сигнал](scope_fields.csv), "
        "[трассы](trace_fields.csv), [все изменения первого сигнала](first_decision_changes.csv)",
    ])
    return "\n".join(lines) + "\n"


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: UNKNOWN if value is None else value for key, value in row.items()} for row in rows)


def run(root, out):
    tape = _load_tape(root)
    days, window = _calendar(tape)
    monthly, monthly_fields, first_changes = [], [], []
    field_scopes = defaultdict(Counter)
    labels = {}
    for day, base, extra in tape.months(days):
        recap, counts, changes = _month(day, base, extra, labels, window)
        monthly.append(recap)
        first_changes.extend(changes)
        scopes = ["ALL", recap["phase"]]
        if day in window:
            scopes.append("FIRST_WINDOW")
        if day == SIGNAL:
            scopes.append("FIRST_DECISION")
        for field in FIELDS:
            origins = {name: counts[field][name] for name in ORIGINS}
            monthly_fields.append({"day": day, "phase": recap["phase"], "field": field, **origins})
            for scope in scopes:
                field_scopes[scope, field].update(origins)
    scope_fields = [
        {"scope": scope, "field": field, **{name: field_scopes[scope, field][name] for name in ORIGINS}}
        for scope in ("ALL", HISTORY, DECISIONS, AFTER, "FIRST_WINDOW", "FIRST_DECISION")
        for field in FIELDS
    ]
    cases, details = _tables(labels)
    summary = _summarize(root, monthly, window, labels)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (
        ("monthly", monthly), ("monthly_fields", monthly_fields), ("scope_fields", scope_fields),
        ("trace_cases", cases), ("trace_fields", details), ("first_decision_changes", first_changes),
    ):
        _write_csv(out / f"{name}.csv", rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary, labels, first_changes), encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
