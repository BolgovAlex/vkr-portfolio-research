"""Расчет покрытия R85 на закрепленных проекциях ключей"""

import csv
from collections import defaultdict
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import (
    CLOSE_FIELDS, COVERAGE_FIELDS, MARK_FIELDS, SCHEDULE_FIELDS, YEARS, InvalidSlice,
    active_at_mark, iso, need, process, window_slot,
)


SOURCE = "8877743493ab263c1388b2952ccb81dbcd6333aa"
R82 = Path("research/hq_reviews/r82/shared")
R83 = Path("research/hq_reviews/r83/shared")
R85 = Path("research/hq_reviews/r85")
CALENDAR_FIELDS = ("year", "date", "trading", "settlement", "signal")


def read_csv(path, fields):
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        need(reader.fieldnames and len(reader.fieldnames) == len(fields)
             and set(reader.fieldnames) == set(fields), path.name, "Заголовок не совпадает с описью")
        rows = list(reader)
        need(all(None not in row and None not in row.values() for row in rows), path.name,
             "Неполная или избыточная строка CSV")
    return rows


def verify_inputs(root):
    hashes = {}
    manifest = root / R85 / "sol_2.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split(maxsplit=1)
        file = root / name
        need(file.is_file(), name, "Отсутствует закрепленный вход", "UNKNOWN")
        need(sha256(file.read_bytes()).hexdigest() == expected, name, "Вход расходится с SHA-256 описи")
        hashes[name] = expected
    return hashes


def calendar_plan(year, calendar, schedule):
    date_rows = [row for row in calendar if row["year"] == year]
    start, last = f"{int(year) - 1}-12-31", f"{year}-12-31"
    dates = [iso(row["date"], f"calendar/{year}") for row in date_rows]
    need(bool(dates) and dates[0].isoformat() == start and dates[-1].isoformat() == last,
         f"calendar/{year}", "Нет полной шкалы старта", "UNKNOWN")
    for previous, current in zip(dates, dates[1:]):
        need(previous < current, f"calendar/{current}", "Повтор или перестановка даты")
        need(current - previous == timedelta(days=1), f"calendar/{current}", "Пропуск даты", "UNKNOWN")
    for row in date_rows:
        need(all(row[flag] in ("0", "1") for flag in ("trading", "settlement", "signal")),
             f"calendar/{row['date']}", "Неверный календарный признак")
    trading = [row["date"] for row in date_rows if row["trading"] == "1"]
    signals = [row["date"] for row in date_rows if row["signal"] == "1"]
    need(len(trading) == 253 and len(signals) == 12, f"calendar/{year}",
         "Ожидаются 253 оценки и 12 сигналов", "UNKNOWN")
    need(trading[0] == signals[0] == start and set(signals) <= set(trading) and trading[-1] not in signals,
         f"calendar/{year}", "Сигнал вне доступной торговой шкалы")
    windows = [row for row in schedule if row["year"] == year]
    need(len(windows) == 12, f"schedule/{year}", "Нет полной сетки окон", "UNKNOWN")
    plan = []
    for slot, (window, signal, end) in enumerate(zip(windows, signals, [*signals[1:], trading[-1]],
                                                     strict=True), 1):
        need(window_slot(window, year) == slot and window["signal"] == signal and window["end"] == end,
             f"schedule/{year}/{signal}", "Окно расходится с известными датами")
        sessions = trading[trading.index(signal) + 1:trading.index(end) + 1]
        need(sessions and sessions[0] == window["next_session"], f"schedule/{year}/{signal}",
             "Первая сессия расходится с календарем")
        plan.append((window, sessions))
    return plan


def load_years(root):
    calendar = read_csv(root / R82 / "calendar.csv", CALENDAR_FIELDS)
    schedule = read_csv(root / R82 / "schedule.csv", SCHEDULE_FIELDS)
    marks = read_csv(root / R85 / "shared/mark_keys.csv", MARK_FIELDS)
    need(all(row["year"] in YEARS for row in (*calendar, *schedule, *marks)), "year", "Строки чужого года")
    for year in YEARS:
        plan = calendar_plan(year, calendar, schedule)
        mark_slices = defaultdict(list)
        close_slices = defaultdict(list)
        for row in marks:
            if row["year"] == year:
                mark_slices[row["signal"]].append(row)
        for row in read_csv(root / R83 / f"keys_{year}.csv", CLOSE_FIELDS):
            need(row["year"] == year, f"keys_{year}/{row['date']}", "Строка чужого года")
            close_slices[row["date"]].append(row)
        need(mark_slices.keys() <= {window["signal"] for window, _ in plan}, f"marks/{year}",
             "Отметка вне сигнальных дат")
        need(close_slices.keys() <= {when for _, days in plan for when in days}, f"closes/{year}",
             "Закрытие вне торговых дат")
        yield year, plan, mark_slices, close_slices


def dated_requests(plan, marks, closes, through=None):
    """Формировать срезы по известным датам, загружая наблюдения при наступлении фазы"""
    previous = None
    seen = set()
    for window, days in plan:
        year, signal = window["year"], window["signal"]
        if through is not None and (signal, "MARK") > through:
            return
        rows = marks.get(signal, [])
        active = active_at_mark(rows, year, signal)
        common = dict(year=year, signal=signal, schedule=window, active=active,
                      previous=previous, seen_before=sorted(seen))
        yield dict(common, date=signal, phase="MARK", rows=rows)
        for when in days:
            if through is not None and (when, "CLOSE") > through:
                return
            yield dict(common, date=when, phase="CLOSE", rows=closes.get(when, []))
        previous = dict(schedule=window, active=active)
        seen.update(active)


def phase_counts(coverage):
    example = coverage[0]
    totals = {key: sum(row["group"] == key for row in coverage) for key in ("NEW", "KEEP", "EXIT", "OLD")}
    return dict(year=example["year"], signal=example["signal"], date=example["date"],
                phase=example["phase"], first=example["first"], cumulative=len(coverage),
                **{key.lower(): value for key, value in totals.items()},
                **{name: sum(row[name] for row in coverage)
                   for name in ("incoming_possible", "order_possible", "price_possible")})


def phase_summary(phases):
    quantities = ("cumulative", "new", "keep", "exit", "old",
                  "incoming_possible", "order_possible", "price_possible")
    return dict(dates=len(phases), active_only_missed_dates=sum(row["exit"] > 0 for row in phases),
                **{name: sum(row[name] for row in phases) for name in quantities})


def premature_roster(by_phase):
    """Ретроспективная проверка двух ошибок только на датах стыка окон"""
    differences = []
    statistics = {}
    for year in YEARS:
        crossed = sorted(when for yyyy, when, phase in by_phase
                         if yyyy == year and phase == "CLOSE" and (year, when, "MARK") in by_phase)
        by_rule = {}
        for rule in ("EARLY_WINDOW", "EARLY_ACTIVE_ONLY"):
            misplaced = []
            for when in crossed:
                close = by_phase[year, when, "CLOSE"]
                mark = by_phase[year, when, "MARK"]
                correct = {row["security_id"] for row in close if row["price_possible"]}
                early = {row["security_id"] for row in mark if row["price_possible"]
                         and (rule == "EARLY_WINDOW" or row["group"] in ("NEW", "KEEP"))}
                for error, codes in (("FALSE_EXCLUSION", correct - early), ("EXTRA_REQUEST", early - correct)):
                    misplaced.extend(
                        dict(year=year, date=when, phase="CLOSE", security_id=code, rule=rule, error=error,
                             signal=close[0]["signal"], premature_signal=mark[0]["signal"])
                        for code in sorted(codes)
                    )
            by_rule[rule] = dict(
                junction_dates=len(crossed),
                false_exclusions=sum(row["error"] == "FALSE_EXCLUSION" for row in misplaced),
                extra_requests=sum(row["error"] == "EXTRA_REQUEST" for row in misplaced),
                false_exclusion_dates=len({row["date"] for row in misplaced if row["error"] == "FALSE_EXCLUSION"}),
                extra_request_dates=len({row["date"] for row in misplaced if row["error"] == "EXTRA_REQUEST"}),
            )
            differences.extend(misplaced)
        statistics[year] = by_rule
    differences.sort(key=lambda row: (row["year"], row["date"], row["phase"], row["security_id"], row["rule"]))
    return differences, statistics


def negative_probes(request):
    """Воспроизводимые нарушения одной разрешенной проекции"""
    rows = request["rows"]
    left, right, *rest = rows
    result = []
    for label, probe in (
        ("MISSING_KEY", rows[1:]),
        ("DUPLICATE_KEY", [*rows, left]),
        ("CHANGED_ORDINAL", [dict(left, ordinal=right["ordinal"]), dict(right, ordinal=left["ordinal"]), *rest]),
    ):
        reply = process(dict(request, rows=probe))
        result.append(dict(year=request["year"], date=request["date"], phase=request["phase"],
                           security_id=left["security_id"], probe=label, status=reply["status"],
                           key=reply["issues"][0]["key"], reason=reply["issues"][0]["reason"]))
    return result


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def integer_text(value):
    return f"{value:,}".replace(",", " ")


def section(statistics, early, by_phase, counts, errors):
    text = [
        "## Какие входы могут затронуть портфель после смены состава",
        "",
        "На каждом сигнале обозначим текущие 16 выпусков через $A$, состав предыдущего окна через $P$ "
        "и все встречавшиеся к этой фазе коды через $U$. Для сигнальных отметок и закрытий сохраняем "
        "верхнее множество $A \\cup P$. На сигнале обязательны отметки $A$. На первом закрытии "
        "нового окна из $A \\cup P$ могут понадобиться цены по заявкам и входящим остаткам. "
        "В последующие дни цена из того же множества может понадобиться для оценки остатка",
        "",
        "В начале $P = \\varnothing$ и счет пуст. Пусть очередное решение достигнуто. Остатки "
        "из состава двух окон назад за пределами $P$ к этому моменту нулевые на всех "
        "продолжившихся ветках. При отказе обязательной продажи положительный остаток сохранялся "
        "до закрытия предыдущего окна включительно и блокировал следующее решение. "
        "До первого исполнения нового окна входящие позиции содержатся в $P$. Исполненные заявки "
        "добавляют только бумаги из $A$, а отказ продажи может оставить бумагу из $P$. "
        "Поэтому до конца окна остатки содержатся в $A \\cup P$, и тот же аргумент применяется "
        "к следующему сигналу. При повторном включении бумага снова входит в $A$ и может потребоваться "
        "для заявки. На входе в такое окно ее остаток структурно равен нулю",
        "",
        "Входящее множество равно $P$ на сигнале и на первом закрытии окна. На остальных закрытиях "
        "оно равно $A \\cup P$. Возможные заявки ограничены $A \\cup P$ на сигнале и первой сессии, "
        "в остальные дни новых заявок нет. Верхняя граница остатков после каждого закрытия равна $A \\cup P$",
        "",
        "| Год | Фаза | Все строки $U$ | NEW | KEEP | EXIT | OLD | Оставить $A \\cup P$ |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year in YEARS:
        for phase in ("MARK", "CLOSE"):
            row = statistics[year][phase]
            data = [integer_text(row[key]) for key in ("cumulative", "new", "keep", "exit", "old",
                                                       "price_possible")]
            text.append(f"| {year} | {phase} | " + " | ".join(data) + " |")
    text.extend([
        "",
        "Знаменатель в каждой строке - число сочетаний торговой даты или сигнала с выпуском "
        "в накопительном перечне этой фазы. Потери фильтра $A$ равны числу сочетаний для "
        "$P \\setminus A$. Сохраняемые и новые входят в запрос, давно неактивные вне "
        "обоих составов структурно исключаются",
        "",
        "### Два окна по обе стороны 31 августа 2021 года",
        "",
        "| Дата | Фаза | Сигнал окна | Возможные входящие | Возможные заявки | Верхняя граница цены |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ])
    wanted = {
        ("2021-08-02", "CLOSE"), ("2021-08-31", "CLOSE"), ("2021-08-31", "MARK"),
        ("2021-09-01", "CLOSE"), ("2021-09-02", "CLOSE"), ("2021-09-30", "CLOSE"),
    }
    for row in counts:
        if row["year"] == "2021" and (row["date"], row["phase"]) in wanted:
            fields = ("date", "phase", "signal", "incoming_possible", "order_possible", "price_possible")
            text.append("| " + " | ".join(str(row[key]) for key in fields) + " |")
    junction = "2021-08-31"
    lost = next(row["security_id"] for row in errors if row["date"] == junction and row["rule"] == "EARLY_WINDOW"
                and row["error"] == "FALSE_EXCLUSION")
    added = next(row["security_id"] for row in errors if row["date"] == junction and row["rule"] == "EARLY_WINDOW"
                 and row["error"] == "EXTRA_REQUEST")
    close = {row["security_id"]: row for row in by_phase["2021", junction, "CLOSE"]}
    mark = {row["security_id"]: row for row in by_phase["2021", junction, "MARK"]}
    restored = next(code for code in sorted(close.keys() & mark.keys())
                    if close[code]["group"] == "EXIT" and mark[code]["group"] == "NEW")
    junction_errors = [row for row in errors if row["date"] == junction and row["rule"] == "EARLY_WINDOW"]
    omitted = sum(row["error"] == "FALSE_EXCLUSION" for row in junction_errors)
    extra = sum(row["error"] == "EXTRA_REQUEST" for row in junction_errors)
    text.extend([
        "",
        f"На закрытии 31 августа код {lost} еще мог оставаться после отказа выхода. "
        f"Код {added} исключен из требования к этому закрытию, его отметка обязательна на новом сигнале. "
        f"Если раньше времени применить к закрытию оба состава нового окна, выпадут {omitted} "
        f"потенциально нужных цен и появятся {extra} лишних запросов. "
        f"Код {restored} показывает повторный вход. На старом закрытии это EXIT, "
        "на новом сигнале это NEW с обязательной отметкой и без входящего остатка "
        "на ветках, дошедших до решения",
        "",
    ])
    for year in YEARS:
        both = early[year]["EARLY_WINDOW"]
        active = early[year]["EARLY_ACTIVE_ONLY"]
        text.append(
            f"В {year} году на {both['junction_dates']} сигнальных закрытиях преждевременная замена окна "
            f"дала {both['false_exclusions']} исключений на {both['false_exclusion_dates']} датах "
            f"и {both['extra_requests']} лишних запросов на {both['extra_request_dates']} датах. "
            f"Подстановка только будущих 16 дала {active['false_exclusions']} исключений "
            f"и {active['extra_requests']} лишних запросов"
        )
        text.append("")
    text.append(
        "Расчет использует [проекцию отметок](../../../shared/mark_keys.csv) и ключи закрытий "
        "[2019](../../../../r83/shared/keys_2019.csv) и [2021](../../../../r83/shared/keys_2021.csv). "
        "Флаги описывают структурную возможность при достижении фазы. Фактические остатки, "
        "исполнение выхода, доступность цены и неизбежность остановки по этим проекциям остаются UNKNOWN. "
        "Ранее возникшие права и расчеты учитываются отдельно"
    )
    return "\n".join(text) + "\n"


def reproduce(root, out):
    hashes = verify_inputs(root)
    coverage, counts, checks = [], [], []
    by_phase = {}
    for year, plan, marks, closes in load_years(root):
        tested = False
        for request in dated_requests(plan, marks, closes):
            result = process(request)
            if result["status"] != "OK":
                issue = result["issues"][0]
                raise InvalidSlice(result["status"], issue["key"], issue["reason"])
            rows = result["coverage"]
            coverage.extend(rows)
            counts.append(phase_counts(rows))
            by_phase[year, request["date"], request["phase"]] = rows
            if request["phase"] == "CLOSE" and not tested:
                checks.extend(negative_probes(request))
                tested = True

    statistics = {year: {phase: phase_summary([row for row in counts
                                               if row["year"] == year and row["phase"] == phase])
                         for phase in ("MARK", "CLOSE")}
                  for year in YEARS}
    differences = [dict(row, difference="CUMULATIVE_EXTRA" if row["group"] == "OLD" else "ACTIVE_ONLY_MISSES")
                   for row in coverage if row["group"] in ("OLD", "EXIT")]
    early, early_stats = premature_roster(by_phase)
    summary = dict(source_sha=SOURCE, inputs_sha256=hashes, status="OK", coverage_rows=len(coverage),
                   coverage=statistics, premature_roster=early_stats, negative_probes=checks,
                   actual_dependency="UNKNOWN", actual_exit="UNKNOWN", price_available="UNKNOWN",
                   market_run="NOT_GRANTED", market_calls=0, optimizer_calls=0)
    out.mkdir(parents=True, exist_ok=False)
    write_csv(out / "coverage.csv", COVERAGE_FIELDS, coverage)
    write_csv(out / "phase_counts.csv", list(counts[0]), counts)
    write_csv(out / "differences.csv", (*COVERAGE_FIELDS, "difference"), differences)
    write_csv(out / "premature_roster.csv", list(early[0]), early)
    write_csv(out / "checks.csv", list(checks[0]), checks)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
                                      + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(statistics, early_stats, by_phase, counts, early), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    try:
        reproduce(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    except InvalidSlice as error:
        print(json.dumps(dict(status=error.status, issues=[error.issue]), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from error
