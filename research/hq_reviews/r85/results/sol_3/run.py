"""Воспроизводимый статический анализ событий Sol 3 на двух календарях R85."""

import csv
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from feed import Calendar, OUTSIDE, UNKNOWN, YEARS, InvalidInput, load_source_select, select


BASE = "8877743493ab263c1388b2952ccb81dbcd6333aa"
R85 = Path("research/hq_reviews/r85")
R82 = Path("research/hq_reviews/r82/shared")
R83 = Path("research/hq_reviews/r83/shared")
GROUPS = ("KEEP", "NEW", "EXIT", "OLD")
DATED = ("year", "signal", "date")
EVENT_SORT = ("year", "date", "phase", "security_id", "kind")


def input_versions(root):
    manifest = R85 / "sol_3.sha256"
    files = {}
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        digest, rel = line.split(maxsplit=1)
        path = root / rel
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise InvalidInput(rel, "INPUT_HASH_MISMATCH")
        files[rel] = digest
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _read(root, name):
    with (root / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def _partition(rows, by):
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row[name] for name in by)
        groups[key].append(row)
    return dict(groups)


class Observations:
    def __init__(self, marks, closes, events):
        self.marks = _partition(marks, ("year", "signal"))
        self.closes = _partition(closes, DATED)
        self.events = _partition(events, DATED)


def load_inputs(root):
    dates = _partition(_read(root, R82 / "calendar.csv"), ("year",))
    calendars = {year: Calendar(year, dates[(year,)]) for year in YEARS}
    schedule = _partition(_read(root, R82 / "schedule.csv"), ("year", "signal"))
    windows = {}
    for key, rows in schedule.items():
        if len(rows) != 1:
            raise InvalidInput("/".join(key), "DUPLICATE_SCHEDULE_KEY")
        windows[key] = rows[0]

    observations = Observations(
        _read(root, R85 / "shared/mark_keys.csv"),
        [row for year in YEARS for row in _read(root, R83 / f"keys_{year}.csv")],
        _read(root, R82 / "events.csv"),
    )
    signals = {(year, s) for year, cal in calendars.items() for s in cal.signals}
    dates = {(year, cal.signals[cal.cut(d)], d)
             for year, cal in calendars.items() for d in cal.trading[1:]}
    for actual, expected, label in ((windows.keys(), signals, "schedule"),
                                     (observations.marks.keys(), signals, "marks"),
                                     (observations.closes.keys(), dates, "closes")):
        if actual != expected:
            key = min(actual ^ expected)
            raise InvalidInput("/".join((label, *key)), "ROSTER_COVERAGE_MISMATCH")
    if observations.events.keys() - dates:
        key = min(observations.events.keys() - dates)
        raise InvalidInput("/".join(("events", *key)), "EVENT_WITHOUT_DAILY_SLICE")
    return calendars, windows, observations


def query_for(observations, windows, calendar, day):
    year, slot = calendar.year, calendar.cut(day)
    signal = calendar.signals[slot]
    previous = calendar.signals[slot - 1] if slot else None
    key = (year, signal, day)
    return {
        "year": year, "signal": signal, "date": day, "schedule": windows.get((year, signal)),
        "marks": observations.marks.get((year, signal)),
        "previous_marks": observations.marks.get((year, previous)) if previous else [],
        "rows": observations.closes.get(key), "events": observations.events.get(key, []),
    }


def _digest(obj):
    serialized = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(serialized.encode("utf-8")).hexdigest()


def classify_all(observations, windows, calendars, source_select, *, reverse=False):
    items = [(year, day) for year, calendar in calendars.items() for day in calendar.trading[1:]]
    if reverse:
        items.reverse()
    reports = {}
    for year, day in items:
        calendar = calendars[year]
        query = query_for(observations, windows, calendar, day)
        reports[year, day] = select(query, calendar=calendar, source_select=source_select)
    return reports


def _bounded(observations, year, signal_limit, day_limit):
    def retain(groups, limit, field):
        return [row for records in groups.values() for row in records
                if row["year"] == year and row[field] <= limit]

    return Observations(
        retain(observations.marks, signal_limit, "signal"),
        retain(observations.closes, day_limit, "date"),
        retain(observations.events, day_limit, "date"),
    )


def cutoff_checks(reports, observations, windows, calendars, source_select):
    checks = []
    for (year, signal), window in sorted(windows.items()):
        cal = calendars[year]
        for side, day in (("FIRST", window["next_session"]), ("END", window["end"])):
            bounded = _bounded(observations, year, signal, day)
            rebuilt = select(query_for(bounded, windows, cal, day), calendar=cal, source_select=source_select)
            same = rebuilt == reports[year, day]
            if not same:
                raise InvalidInput(f"{year}/{signal}/{day}", "FUTURE_CUTOFF_CHANGED_RESULT")
            checks.append({
                "year": year, "signal": signal, "date": day, "phase": "CLOSE", "boundary": side,
                "last_mark_signal": max(s for y, s in bounded.marks),
                "last_observed_close": max(d for y, s, d in bounded.closes),
                "known_trading_dates_kept": len(cal.trading), "status": "OK", "sha256": _digest(rebuilt),
            })
    return checks


def rejection_checks(observations, windows, calendars, source_select):
    cal = calendars["2021"]
    day = "2021-08-31"
    baseline = query_for(observations, windows, cal, day)

    dropped_event = {**baseline, "events": baseline["events"][1:]}
    target = next(row["security_id"] for row in baseline["rows"] if row["ordinal"] == "" and row["event_rows"] == "0")
    dropped_close = {**baseline, "rows": [row for row in baseline["rows"] if row["security_id"] != target]}
    reordered = {**baseline, "marks": list(reversed(baseline["marks"])),
                 "rows": list(reversed(baseline["rows"])), "events": list(reversed(baseline["events"]))}
    next_keys = observations.marks[cal.year, day]
    future_mark = {**baseline, "marks": baseline["marks"] + next_keys[:1]}
    bad_previous = deepcopy(baseline)
    old = [row for row in bad_previous["previous_marks"] if row["ordinal"]]
    old[0]["ordinal"] = old[1]["ordinal"]
    bad_schedule = {**baseline, "signal": day}
    duplicate_event = {**baseline, "events": baseline["events"] + baseline["events"][:1]}

    baseline_result = select(baseline, calendar=cal, source_select=source_select)
    cases = (
        ("ROWS_REVERSED", reordered, "OK", ""),
        ("DROP_EVENT", dropped_event, "STOP", "COVERAGE_EVENT_MISMATCH"),
        ("DROP_ZERO_EVENT_CLOSE_KEY", dropped_close, "STOP", "CLOSE_ROSTER_MISMATCH"),
        ("APPEND_FUTURE_MARK", future_mark, "STOP", "MARK_OUTSIDE_SIGNAL"),
        ("SWAP_PREVIOUS_ORDINAL_TO_DUPLICATE", bad_previous, "STOP", "INVALID_OR_DUPLICATE_MARK_ORDINAL"),
        ("USE_SAME_DAY_SIGNAL_AT_CLOSE", bad_schedule, "STOP", "SIGNAL_NOT_STRICTLY_BEFORE_CLOSE"),
        ("DUPLICATE_EVENT", duplicate_event, "STOP", "DUPLICATE_EVENT"),
    )
    checks = []
    for label, probe, status, reason in cases:
        out = select(probe, calendar=cal, source_select=source_select)
        issue = out["issues"][0] if "issues" in out else {"key": "", "reason": ""}
        if (out["status"], issue["reason"]) != (status, reason) or (status == "OK" and out != baseline_result):
            raise InvalidInput(f"{cal.year}/{day}/{label}", "REJECTION_PROBE_DID_NOT_MATCH")
        checks.append({
            "year": cal.year, "signal": baseline["signal"], "date": day, "phase": "CLOSE",
            "case": label, "status": status, **issue,
        })
    return checks


def _sort(rows, fields):
    return sorted(rows, key=lambda row: tuple(row[k] for k in fields))


def _counts(rows):
    return {"rows": len(rows), "dates": len({row["date"] for row in rows})}


def describe_year(rows, schedule, day_reports):
    unsupported = [row for row in rows if row["unsupported"]]
    potential = [row for row in rows if row["incoming_possible"]]
    potential_bad = [row for row in unsupported if row["incoming_possible"]]
    eligible_schedules = [row for row in schedule if row["incoming_possible_at_origin"]]
    lost_to_active_filter = [row for row in potential if row["group"] == "EXIT"]
    carried_past_possible_hold = [
        row for row in eligible_schedules if row["plan_pay_close"] not in (OUTSIDE, UNKNOWN)
        and row["security_id"] not in day_reports[row["plan_pay_close"]]["incoming_ids"]
    ]
    return {
        "closes": len(day_reports),
        "incoming_first_close_empty": not day_reports[min(day_reports)]["incoming_ids"],
        "daily_keys_checked": sum(day["cumulative_ids_count"] for day in day_reports.values()),
        "event_coverage_rows": sum(day["event_rows_checked"] for day in day_reports.values()),
        "events": _counts(rows), "incoming_possible": _counts(potential),
        "excluded_new_accrual": _counts([row for row in rows if not row["incoming_possible"]]),
        "current_only_false_exclusions": _counts(lost_to_active_filter),
        "current_only_false_inclusions": _counts([row for row in rows if row["group"] == "NEW" and row["first"]]),
        "unsupported": _counts(unsupported), "unsupported_kind": dict(Counter(row["kind"] for row in unsupported)),
        "unsupported_incoming_possible": _counts(potential_bad),
        "unsupported_excluded_new_accrual": _counts([row for row in unsupported if not row["incoming_possible"]]),
        "unsupported_current_only_false_exclusions": _counts([row for row in lost_to_active_filter if row["unsupported"]]),
        "events_by_group": {group: _counts([row for row in rows if row["group"] == group]) for group in GROUPS},
        "unsupported_by_group": {
            group: _counts([row for row in unsupported if row["group"] == group]) for group in GROUPS
        },
        "unsupported_partition_by_incoming_condition": dict(Counter(row["incoming_condition"] for row in unsupported)),
        "first_possible_unsupported": potential_bad[0] if potential_bad else UNKNOWN,
        "conditional_schedules": {
            "all": len(schedule), "possible_at_origin": len(eligible_schedules),
            "outside_all": sum(row["plan_pay_close"] == OUTSIDE for row in schedule),
            "outside_possible_at_origin": sum(row["plan_pay_close"] == OUTSIDE for row in eligible_schedules),
            "unknown_scheduled": sum(row["plan_pay_close"] == UNKNOWN for row in schedule),
            "possible_in_year_plan_despite_no_incoming_at_pay_close": len(carried_past_possible_hold),
        },
    }, carried_past_possible_hold


def witnesses_for(year, events, schedules, details, carried, report_for_day):
    cases = [
        ("FIRST_POTENTIAL_UNSUPPORTED", details["first_possible_unsupported"]),
        ("ACTIVE_FILTER_MISSES_EXIT", next(row for row in events
                                        if row["unsupported"] and row["group"] == "EXIT")),
        ("CUMULATIVE_FILTER_INCLUDES_OLD", next(row for row in events
                                              if row["unsupported"] and row["group"] == "OLD")),
    ]
    by_key = {(row["date"], row["security_id"], row["kind"]): row for row in events}
    by_right_key = {(row["date"], row["security_id"], row["kind"]): row for row in schedules}
    if carried:
        right = carried[0]
        origin = by_key[right["date"], right["security_id"], right["kind"]]
        cases.append(("OLD_RIGHT_DESPITE_NO_POSITION_AT_PAY_CLOSE", origin))
    outside = next((row for row in schedules if row["plan_pay_close"] == OUTSIDE
                    and row["incoming_possible_at_origin"]), None)
    if outside:
        origin = by_key[outside["date"], outside["security_id"], outside["kind"]]
        cases.append(("RIGHT_PLAN_OUTSIDE_START", origin))
    if year == "2021":
        cases += [
            ("NEW_BEFORE_FIRST_TRADE", next(row for row in events if row["group"] == "NEW" and row["first"])),
            ("SAME_DAY_NEW_SIGNAL_IS_FUTURE_AT_CLOSE", by_key["2021-08-31", "CUSIP.756109104", "dividends"]),
        ]
    result = []
    for case, event in cases:
        schedule = by_right_key.get((event["date"], event["security_id"], event["kind"]))
        due = schedule["plan_pay_close"] if schedule else UNKNOWN
        due_report = report_for_day.get(due)
        result.append({
            "year": year, "signal": event["signal"], "date": event["date"], "phase": "CLOSE",
            "security_id": event["security_id"], "kind": event["kind"], "case": case,
            "group": event["group"], "first": event["first"], "incoming_possible": event["incoming_possible"],
            "status": event["status"], "scheduled": event["scheduled"], "plan_pay_close": due,
            "pay_close_signal": due_report["signal"] if due_report else due,
            "incoming_possible_at_pay_close": int(event["security_id"] in due_report["incoming_ids"])
            if due_report else due,
        })
    return result


def chapter(summary, examples):
    global_stats = summary["combined"]
    figures = [
        "## События до сделки и сохранение прежних прав",
        "",
        "На двух годовых календарях США 2019 и 2021 годов сверены записи событий с дневными счетчиками "
        "и проекцией ключей отметок. Знаменатель - "
        f"{global_stats['events']} записей с ключом год, окно, дата, выпуск и вид события "
        "на 504 закрытиях. Даты считаются внутри каждого старта. "
        "[События](../../../../r82/shared/events.csv), [ключи 2019](../../../../r83/shared/keys_2019.csv), "
        "[ключи 2021](../../../../r83/shared/keys_2021.csv), [ключи сигналов](../../../shared/mark_keys.csv)",
        "",
        "Пусть $A_s$ - активные выпуски текущего окна, а $P_s$ - состав предыдущего сигнала. "
        "Для историй, дошедших до данной фазы, верхний набор входящих позиций равен $P_s$ на первой сессии "
        "и $A_s \\cup P_s$ на последующих. На пустом старте $P_s=\\varnothing$. Право проверяется до сделки, "
        "поэтому купленная в первую сессию новая бумага может попасть во входящий набор только со следующего дня",
        "",
        "Обязательная продажа назначена на первую сессию окна. При отказе прежняя позиция "
        "остается возможной до последнего закрытия этого окна включительно, а очередное решение блокируется. "
        "Поэтому в истории, дошедшей до следующего окна, давно выбывшая бумага уже вне верхней границы. "
        "Повторно включенная бумага получает класс NEW, если ее не было на предыдущем сигнале",
        "",
        "| Старт | Все события | Неподдержанные строки / даты | Неподдержанные с возможным остатком / даты | Вне верхней границы, строк | Из них неподдержанных | Пропущено фильтром активных / из них неподдержанных |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for year in YEARS:
        s = summary["years"][year]

        def ratio(field):
            return f"{s[field]['rows']} / {s[field]['dates']}"

        figures.append(
            f"| {year} | {s['events']['rows']} | {ratio('unsupported')} | {ratio('unsupported_incoming_possible')} "
            f"| {s['excluded_new_accrual']['rows']} | {s['unsupported_excluded_new_accrual']['rows']} "
            f"| {s['current_only_false_exclusions']['rows']} / {s['unsupported_current_only_false_exclusions']['rows']} |"
        )

    def example(year, label):
        return next(row for row in examples if row["year"] == year and row["case"] == label)

    y19 = example("2019", "FIRST_POTENTIAL_UNSUPPORTED")
    y21 = example("2021", "FIRST_POTENTIAL_UNSUPPORTED")
    exit19 = example("2019", "ACTIVE_FILTER_MISSES_EXIT")
    old21 = example("2021", "SAME_DAY_NEW_SIGNAL_IS_FUTURE_AT_CLOSE")
    exit21 = example("2021", "ACTIVE_FILTER_MISSES_EXIT")
    carry19 = example("2019", "OLD_RIGHT_DESPITE_NO_POSITION_AT_PAY_CLOSE")
    outside19 = example("2019", "RIGHT_PLAN_OUTSIDE_START")
    new21 = example("2021", "NEW_BEFORE_FIRST_TRADE")
    carry_counts = {year: summary["years"][year]["conditional_schedules"]
                    ["possible_in_year_plan_despite_no_incoming_at_pay_close"] for year in YEARS}
    figures += [
        "",
        f"Первые неподдержанные события с возможным остатком - {y19['date']} {y19['security_id']} "
        f"и {y21['date']} {y21['security_id']}. Исходный STOP описывает недостаточность условий события. "
        "Возможная зависимость требует положительного входящего остатка и достигнутой фазы",
        "",
        f"На {exit19['date']} выпуск {exit19['security_id']} уже вышел из активного состава окна "
        f"{exit19['signal']}, но мог оставаться после отказа обязательной продажи. "
        f"На {exit21['date']} то же условие действует для {exit21['security_id']}. "
        f"На закрытии {old21['date']} этот выпуск уже OLD и накопительный перечень держит лишнюю "
        f"для нового начисления строку STOP. Закрытие относится к сигналу {old21['signal']}. "
        "Состав по новому сигналу 31.08 применяется после этой фазы",
        "",
        f"Событие {new21['date']} по {new21['security_id']} приходится на первую сессию пустого старта 2021 года. "
        "Код входит в активный состав, а право в этот день потребовало бы позицию до покупки",
        "",
        "Дата из записи о выплате определяет первое торговое закрытие не раньше планового срока. "
        f"Если по {carry19['security_id']} право возникло {carry19['date']}, срок {carry19['scheduled']} "
        f"соответствует закрытию {carry19['plan_pay_close']}. На этой сессии выпуск вне обоих смежных составов, "
        f"а условие погашения прежнего права сохраняется. По {outside19['security_id']} от {outside19['date']} "
        f"срок OUTSIDE лежит за границей старта. Таких условных сроков {global_stats['outside_schedules']}, "
        f"из них {global_stats['outside_possible_at_origin']} относятся к событиям с возможной входящей позицией. "
        f"Для {carry_counts['2019']} сроков в 2019 году и {carry_counts['2021']} в 2021 году "
        "входящий остаток при начислении возможен, а на плановом закрытии выплаты выпуск уже вне "
        "верхней границы входящего остатка",
        "",
        "Вывод касается верхней границы зависимости на наблюдениях разработки. "
        "Фактические количества, суммы, зачисления, расходуемость и даты остановок конкретных счетов остаются UNKNOWN",
    ]
    return "\n".join(figures) + "\n"


def _write_csv(target, filename, rows, key):
    sorted_rows = _sort(rows, key)
    with (target / filename).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(sorted_rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted_rows)


def _write_json(target, name, obj):
    (target / name).write_text(json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                          indent=2) + "\n", encoding="utf-8")


def run(root, target):
    versions = input_versions(root)
    calendars, windows, observations = load_inputs(root)
    source_select = load_source_select(root)
    reports = classify_all(observations, windows, calendars, source_select)
    if reports != classify_all(observations, windows, calendars, source_select, reverse=True):
        raise InvalidInput("slices", "REVERSE_ORDER_CHANGED_RESULT")
    for (year, date), row in reports.items():
        if row["status"] != "OK":
            issue = row["issues"][0]
            raise InvalidInput(issue["key"], issue["reason"])
    cutoffs = cutoff_checks(reports, observations, windows, calendars, source_select)
    rejected = rejection_checks(observations, windows, calendars, source_select)
    slices, events, rights, examples = [], [], [], []
    years = {}
    for year in YEARS:
        days = {day: report for (start, day), report in reports.items() if start == year}
        year_events = _sort([row for report in days.values() for row in report["events"]], EVENT_SORT)
        scheduled = _sort([row for report in days.values() for row in report["rights_schedule"]], EVENT_SORT)
        years[year], carried = describe_year(year_events, scheduled, days)
        events.extend(year_events)
        rights.extend(scheduled)
        examples.extend(witnesses_for(year, year_events, scheduled, years[year], carried, days))
        for day, report in days.items():
            slices.append({
                "year": year, "signal": report["signal"], "date": day, "phase": "CLOSE",
                "previous_signal": report["previous_signal"], "first": report["first"],
                "cumulative_ids": report["cumulative_ids_count"], "incoming_ids": len(report["incoming_ids"]),
                "event_rows_checked": report["event_rows_checked"], "status": report["status"],
                "incoming_ids_sha256": _digest(report["incoming_ids"]), "slice_sha256": _digest(report),
            })
    summary = {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_REACHABLE_CLOSES_ONLY",
        "years": years, "combined": {
            "events": len(events), "unsupported": sum(row["unsupported"] for row in events),
            "unsupported_possible": sum(row["unsupported"] and row["incoming_possible"] for row in events),
            "outside_schedules": sum(row["plan_pay_close"] == OUTSIDE for row in rights),
            "outside_possible_at_origin": sum(row["plan_pay_close"] == OUTSIDE and row["incoming_possible_at_origin"]
                                              for row in rights),
        },
        "checks": {"reversed_closes": len(reports), "cutoffs": len(cutoffs), "stop_probes": sum(row["status"] == "STOP" for row in rejected)},
        "actual_holdings": UNKNOWN, "actual_payment_amounts": UNKNOWN, "actual_cash_availability": UNKNOWN,
        "actual_book_stop_dates": UNKNOWN,
    }
    target.mkdir()
    _write_csv(target, "events.csv", events, EVENT_SORT)
    _write_csv(target, "rights_schedule.csv", rights, EVENT_SORT)
    _write_csv(target, "slices.csv", slices, ("year", "date", "phase"))
    _write_csv(target, "cutoffs.csv", cutoffs, ("year", "date", "phase", "boundary"))
    _write_csv(target, "probes.csv", rejected, ("year", "date", "phase", "case"))
    _write_csv(target, "witnesses.csv", examples, (*EVENT_SORT, "case"))
    _write_json(target, "input_versions.json", versions)
    _write_json(target, "summary.json", summary)
    (target / "section.md").write_text(chapter(summary, examples), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except InvalidInput as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": "STOP", "base_commit": BASE, "issues": [exc.issue]})
        raise SystemExit(str(exc)) from None
