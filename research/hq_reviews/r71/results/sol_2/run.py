"""Подготовка календаря и причинные проверки без счета и исполнения"""

import csv
import io
import json
import sys
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from itertools import chain, permutations
from pathlib import Path
from tempfile import TemporaryDirectory


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
from adapter import Refusal, iso_day, require


BASE = "bd144384d1506ffce6287478e3f6e1db682e765a"
FOLDER = "research/hq_reviews/r71"
INVENTORY = f"{FOLDER}/role.sha256"
PIN = "dc67538233f8e9d00734f54afb4b8a243322b597de8550a2dfe74663605b20ae"
FILE_PATHS = {
    **{name: f"{FOLDER}/layout/{name}.csv" for name in ("windows", "sessions", "marks", "closes", "execution")},
    "scale": f"{FOLDER}/factors/scale.csv",
    "summary": f"{FOLDER}/factors/summary.json",
}
START, END, SHORT_END = "2019-12-31", "2020-12-30", "2020-02-03"
START_MICRO = 100_000 * 1_000_000
MODELS = ("H", "B", "M")
MASSES = {0: "1/9", 1: "4/9", 2: "4/9"}
DAY_FIELDS = ("t", "date", "signal", "next_close")


def read_blob(root, relative):
    try:
        return (root / relative).read_bytes()
    except FileNotFoundError as error:
        raise Refusal("UNKNOWN", relative, "Нет закрепленного файла") from error


def load_inputs(root):
    inventory = read_blob(root, INVENTORY)
    require(sha256(inventory).hexdigest() == PIN, INVENTORY, "Изменился SHA-256 описи")
    pinned = {path: digest for digest, path in (line.split(maxsplit=1) for line in inventory.decode().splitlines())}
    contents, hashes = {}, {INVENTORY: PIN}
    for name, path in FILE_PATHS.items():
        blob = read_blob(root, path)
        digest = sha256(blob).hexdigest()
        require(pinned.get(path) == digest, path, "Изменился SHA-256 входа")
        contents[name], hashes[path] = blob, digest
    meta = json.loads(contents.pop("summary"))
    require(meta["scale_sha256"] == hashes[FILE_PATHS["scale"]], "factors/summary", "Опись шкалы расходится с таблицей")
    return {name: csv_rows(blob, name) for name, blob in contents.items()}, hashes, meta


def csv_rows(blob, key):
    reader = csv.DictReader(io.StringIO(blob.decode(), newline=""))
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), key, "Некорректный заголовок")
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), key, "Строка не соответствует заголовку")
    return rows


def indexed(rows, fields, key):
    result = {}
    for row in rows:
        item = tuple(row.get(field) for field in fields)
        require(all(item), key, "Нет части ключа", "UNKNOWN")
        require(item not in result, key, "Повтор ключа " + "/".join(item))
        result[item] = row
    return result


def exact_count(size, target, key):
    require(size >= target, key, "Не хватает записей", "UNKNOWN")
    require(size == target, key, "Есть лишние записи")


def build_calendar(windows, sessions):
    exact_count(len(windows), 12, "windows")
    exact_count(len(sessions), 252, "sessions")
    window_index = indexed(windows, ("signal",), "windows")
    by_signal, by_day = defaultdict(list), {}
    previous = START
    for row in sessions:
        stamp = iso_day(row["date"], "sessions/date")
        signal = row["signal"]
        require(stamp > previous and (signal,) in window_index, f"sessions/{stamp}", "Повтор, нарушение порядка или неизвестный сигнал")
        by_signal[signal].append(stamp)
        by_day[stamp] = signal
        previous = stamp

    next_to_signal = {}
    previous = START
    for row in windows:
        signal = row["signal"]
        days = by_signal[signal]
        require(signal == previous, f"windows/{signal}", "Сигнал должен совпадать с предыдущим закрытием")
        require(days, f"windows/{signal}", "Нет сессий окна", "UNKNOWN")
        require(signal < days[0] and row["execution"] == days[0] and row["end"] == days[-1]
                and len(days) == int(row["sessions"]), f"windows/{signal}", "Границы или число сессий расходятся")
        next_to_signal[days[0]] = signal
        previous = days[-1]
    require(previous == END and next(reversed(by_day)) == END, "calendar/end", "Неверная конечная дата")

    grid = []
    for t, stamp in enumerate((START, *by_day)):
        signal = int((stamp,) in window_index)
        next_close = int(stamp in next_to_signal)
        phases = ["initial_valuation"] if t == 0 else ["valuation_at_close"]
        if next_close:
            phases.insert(0, "limit_check_at_close")
        if signal:
            phases.append("signal_after_valuation")
        grid.append({"t": t, "date": stamp, "signal": signal, "next_close": next_close,
                     "valuation_window": by_day.get(stamp, ""), "limit_for_signal": next_to_signal.get(stamp, ""),
                     "phase_order": "|".join(phases)})
    return grid


def verify_layout(data, grid):
    windows = {row["signal"]: row for row in data["windows"]}
    marks = indexed(data["marks"], ("signal", "security_id"), "marks")
    closes = indexed(data["closes"], ("signal", "date", "security_id"), "closes")
    execution = indexed(data["execution"], ("signal", "date", "security_id"), "execution")
    for name, rows, expected in (("marks", marks, 490), ("closes", closes, 10319), ("execution", execution, 490)):
        exact_count(len(rows), expected, name)
    for (signal, sid), row in marks.items():
        require(signal in windows and row["next_session"] == windows[signal]["execution"],
                f"marks/{signal}/{sid}", "Отметка не связана с первой сессией окна")
    expected_execution_keys = {(signal, row["next_session"], sid) for (signal, sid), row in marks.items()}
    require(execution.keys() == expected_execution_keys and execution.keys() <= closes.keys(), "execution",
            "Ключи первой сессии расходятся с отметками или закрытиями")
    owner = {row["date"]: row["valuation_window"] for row in grid if row["t"]}
    for signal, stamp, sid in closes:
        require(owner.get(stamp) == signal, f"closes/{stamp}/{sid}", "Ключ закрытия вне своего окна")
    close_counts = Counter(signal for signal, _, _ in closes)
    mark_counts = Counter(signal for signal, _ in marks)
    for signal, row in windows.items():
        require(close_counts[signal] == int(row["daily_keys"]) and mark_counts[signal] == int(row["known"]),
                f"layout/{signal}", "Число ключей окна расходится с описью")
    return {"mark_keys": len(marks), "execution_keys": len(execution), "close_keys": len(closes),
            "unknown_close_keys": sum(row["admissible"] == "UNKNOWN" for row in closes.values())}


def positive_level(row, field):
    key = f"{row['date']}/{field}"
    value = adapter.present(row, field, key)
    try:
        number = Decimal(value)
    except ArithmeticError as error:
        raise Refusal("STOP", key, "Неверный уровень индекса") from error
    require(number.is_finite() and number > 0, key, "Уровень должен быть конечным и строго положительным")
    return Fraction(number)


def timeline_from_levels(days, index, donor):
    """Вычислить s только из переданных строк даты, индекса и уровня"""
    require(days, "levels/calendar", "Нет начальной оценки", "UNKNOWN")
    require(len(days) == len(index) == len(donor), "levels", "Длины календаря, индекса и уровня различаются")
    initial_index = positive_level(index[0], "adjusted_close")
    result = []
    for day, point, level in zip(days, index, donor, strict=True):
        require(
            (int(day["t"]), day["date"]) == (int(point["t"]), point["date"]) == (int(level["t"]), level["date"]),
            f"levels/{day['date']}", "Ключи даты и шага расходятся",
        )
        native = positive_level(point, "adjusted_close") / initial_index
        multiplier = positive_level(level, "donor_level") / native
        result.append({"t": int(day["t"]), "date": day["date"], "scale": str(multiplier),
                       "signal": int(day["signal"]), "next_close": int(day["next_close"])})
    return result


def load_scale(rows, grid):
    grouped = {regime: [] for regime in MASSES}
    for row in rows:
        code = row["regime"]
        require(code in ("0", "1", "2"), "scale/regime", "Неизвестный режим")
        regime = int(code)
        require(row["mass"] == MASSES[regime], f"scale/{regime}/mass", "Масса расходится с постановкой")
        grouped[regime].append(row)

    timelines = {}
    common_index = [row["adjusted_close"] for row in grouped[0]]
    for regime, factors in grouped.items():
        exact_count(len(factors), len(grid), f"scale/{regime}")
        require([row["adjusted_close"] for row in factors] == common_index, f"scale/{regime}", "Опубликованные уровни исходного индекса различаются")
        first = positive_level(factors[0], "adjusted_close")
        timeline = timeline_from_levels(grid, factors, factors)
        for day, factor, derived in zip(grid, factors, timeline, strict=True):
            stamp = day["date"]
            require((factor["signal"], factor["next_close"]) == (str(day["signal"]), str(day["next_close"])),
                    f"scale/{regime}/{stamp}", "Признаки фаз расходятся с календарем")
            native_key = f"scale/{regime}/{stamp}/native_level"
            scale_key = f"scale/{regime}/{stamp}/scale"
            native = adapter.scale_value(adapter.present(factor, "native_level", native_key), native_key)
            scale = adapter.scale_value(adapter.present(factor, "scale", scale_key), scale_key)
            require(native == positive_level(factor, "adjusted_close") / first and scale == Fraction(derived["scale"]),
                    f"scale/{regime}/{stamp}", "Опубликованный коэффициент расходится с отношением уровней")
        answer = adapter.process(request_for(regime, END, timeline))
        require(answer["status"] == "OK", f"scale/{regime}", answer.get("reason", "Ошибка шкалы"), answer["status"])
        timelines[regime] = timeline
    return grouped, timelines


def request_for(regime, through, timeline):
    return {"op": "slice", "regime": regime, "through": through, "timeline": timeline}


def cut_at(rows, through):
    """Остановить чтение на строке границы, включая ее"""
    prefix = []
    for row in rows:
        stamp = row["date"]
        if stamp > through:
            break
        prefix.append(row)
        if stamp == through:
            break
    return prefix


def csv_write(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fields, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def physical_timeline(directory, days, factors):
    parts = (
        ("days", DAY_FIELDS, days),
        ("index", ("t", "date", "adjusted_close"), factors),
        ("donor", ("t", "date", "donor_level"), factors),
    )
    tables = []
    for name, fields, rows in parts:
        file = directory / f"{name}.csv"
        csv_write(file, fields, rows)
        tables.append(csv_rows(file.read_bytes(), name))
    return timeline_from_levels(*tables)


def bound_slice(regime, through, timeline, grid):
    answer = adapter.process(request_for(regime, through, timeline))
    if answer["status"] != "OK":
        return answer
    expected = cut_at(grid, through)
    if [tuple(row[k] for k in DAY_FIELDS) for row in timeline] != [tuple(row[k] for k in DAY_FIELDS) for row in expected]:
        return {"status": "STOP", "reason": "Префикс расходится с ожидаемыми датами и фазами", "key": "calendar"}
    return answer


def synthetic_state_slice(model, state, request):
    """Проверка владельца только для пустого испытательного контейнера"""
    if (state["model"], state["regime"], state["start_date"]) != (model, request["regime"], START):
        return {"status": "STOP", "reason": "Пустой контейнер принадлежит другой книге или режиму", "key": "state"}
    return adapter.process(request)


def without_tail(prefix):
    yield from prefix
    raise AssertionError("Запрошена строка за границей")


def prefix_checks(grid, factors, timelines):
    records = []

    def record(case, regime, through, rows, answer, expected, *, model="", state_regime="", unbound_status=""):
        require(answer["status"] == expected, f"prefixes/{case}/{regime}/{through}", "Неверный результат проверки")
        records.append({
            "case": case, "regime": regime, "model": model, "state_regime": state_regime, "through": through,
            "rows_sent": len(rows), "expected": expected, "status": answer["status"],
            "standalone_status": unbound_status, "result_date": answer.get("date", ""), "result_t": answer.get("t", ""),
            "result_scale": answer.get("scale", ""), "reason": answer.get("reason", ""),
        })

    boundaries = [row for row in grid if row["signal"] or row["next_close"]]
    with TemporaryDirectory() as temp:
        for regime, timeline in timelines.items():
            for boundary in boundaries:
                through = boundary["date"]
                expected = cut_at(timeline, through)
                days, levels = cut_at(grid, through), cut_at(factors[regime], through)
                physical = physical_timeline(Path(temp), days, levels)
                require(physical == expected == cut_at(without_tail(expected), through),
                        f"prefixes/{regime}/{through}", "Физический срез расходится с доступной частью")
                answer = bound_slice(regime, through, physical, grid)
                require(answer == {"status": "OK", **expected[-1]}, f"prefixes/{regime}/{through}", "Неверная граница среза")
                record("physical_files", regime, through, physical, answer, "OK")

                changed_row = {**timeline[boundary["t"] + 1], "scale": "123456789/7"}
                changed_source = chain(expected, [changed_row], timeline[boundary["t"] + 2:])
                patched_prefix = cut_at(changed_source, through)
                mutated = bound_slice(regime, through, patched_prefix, grid)
                require(patched_prefix == physical and mutated == answer,
                        f"prefixes/{regime}/{through}", "Коэффициент следующего дня изменил ответ")
                record("changed_next_scale", regime, through, patched_prefix, mutated, "OK")

    short = {regime: cut_at(timeline, SHORT_END) for regime, timeline in timelines.items()}
    for regime, rows in short.items():
        with_gap = [*rows[:2], *rows[3:]]
        reindexed = [{**row, "t": t} for t, row in enumerate(with_gap)]
        unbound = adapter.process(request_for(regime, SHORT_END, reindexed))
        require(unbound["status"] == "OK", f"prefixes/{regime}/reindexed", "Контроль не разделяет структуру и календарь")
        checks = (
            ("missing_inner_step", with_gap, "STOP", ""),
            ("missing_calendar_date_reindexed", reindexed, "STOP", unbound["status"]),
            ("truncated_current", rows[:-1], "UNKNOWN", ""),
            ("unfiltered_tail", timelines[regime][:len(rows) + 1], "STOP", ""),
        )
        for case, sample, status, standalone in checks:
            answer = bound_slice(regime, SHORT_END, sample, grid)
            record(case, regime, SHORT_END, sample, answer, status, unbound_status=standalone)

    states = {(model, regime): {"model": model, "regime": regime, "start_date": START, "payload": {}}
              for model in MODELS for regime in MASSES}
    original = deepcopy(states)
    states["H", 0]["payload"]["marker"] = True
    require(sum(bool(state["payload"]) for state in states.values()) == 1, "state", "Контейнеры разделяют изменяемые данные")
    states["H", 0]["payload"].clear()
    for (model, regime), state in states.items():
        rows = short[regime]
        request = request_for(regime, SHORT_END, rows)
        answer = synthetic_state_slice(model, state, request)
        record("synthetic_state_owner", regime, SHORT_END, rows, answer, "OK", model=model, state_regime=regime)
    for model in MODELS:
        for regime, other in permutations(MASSES, 2):
            rows = short[regime]
            request = request_for(regime, SHORT_END, rows)
            answer = synthetic_state_slice(model, states[model, other], request)
            record("synthetic_state_swap", regime, SHORT_END, rows, answer, "STOP", model=model, state_regime=other)
    require(states == original, "state", "Проверка изменила контейнер")
    return records


def obligations(grid):
    counts = {
        "start_date": START, "last_date": END, "planned_initial_nav_micro": START_MICRO, "planned_initial_positions": 0,
        "annual_marks": len(grid), "annual_decision_slots": sum(row["signal"] for row in grid),
        "annual_next_close_checks": sum(row["next_close"] for row in grid), "annual_transitions": len(grid) - 1,
        "annual_signal_order": "|".join(row["date"] for row in grid if row["signal"]),
        "short_through": SHORT_END, "resource_status": "NOT_GRANTED", "annual_outcome": "UNKNOWN",
    }
    short = cut_at(grid, SHORT_END)
    counts.update(short_marks=len(short), short_signal_checks=sum(row["signal"] for row in short),
                  short_next_close_checks=sum(row["next_close"] for row in short), short_transitions=len(short) - 1)
    return [{"model": model, "regime": regime, "mass": mass, **counts}
            for regime, mass in MASSES.items() for model in MODELS]


def chapter(grid, plan, checks, layout):
    verdicts = Counter(row["case"] for row in checks)
    item = plan[0]
    total_decisions = sum(row["annual_decision_slots"] for row in plan)
    total_transitions = sum(row["annual_transitions"] for row in plan)
    overlaps = sum(bool(row["t"] and row["signal"]) for row in grid)
    return rf"""# Календарь и причинные срезы трех сценариев США

Окно с 31.12.2019 по 30.12.2020 включает {len(grid)} оценок вместе с начальной, {len(grid) - 1} перехода и {item["annual_decision_slots"]} сигналов. В каждом окне проверены порядок, число сессий, первая и последняя даты. Начальная оценка добавлена один раз, далее каждой строке сессии соответствует ровно один шаг. На {overlaps} стыках окон дата оценки одновременно служит датой сигнала следующего окна [календарь](calendar.csv)

Календарные ключи сверены с {layout["mark_keys"]} отметками сигнала, {layout["execution_keys"]} строками первого закрытия и {layout["close_keys"]} дневными ключами. По {layout["unknown_close_keys"]} дневным ключам цена исходно неизвестна. Зависимость будущей книги от такого ключа потребует собственных позиций и заявок

Для режима $j$ на шаге $t$ множитель равен $s_{{j,t}}=L_{{j,t}}A_0/A_t$, где $L$ - уровень режима, $A$ - опубликованный скорректированный индекс. Срез на дату $d$ содержит только шаги с датой до $d$ включительно и возвращает запись $d$. В первом закрытии после сигнала текущая отметка в условной схеме используется для проверки лимита и оценки. В дату решения оценка завершившегося окна предшествует сигналу нового окна

| Дата | Шаг | Фазы после закрытия |
| --- | ---: | --- |
| 31.12.2019 | 0 | Начальная оценка, первый сигнал с единичной шкалой |
| 02.01.2020 | 1 | Проверка лимита первого сигнала, переоценка |
| 31.01.2020 | 21 | Переоценка первого окна, второй сигнал |
| 03.02.2020 | 22 | Проверка лимита второго сигнала, переоценка |
| 30.12.2020 | 252 | Последняя переоценка |

Например, для сигнала 31 января срез заканчивается шагом 21. Коэффициент 3 февраля подается только в срезе шага 22. Для трех режимов испытаны по 24 границы с физически обрезанными файлами календаря, индекса и уровня, всего {verdicts["physical_files"]} среза. Все ответы совпали с префиксом опубликованного ряда. В {verdicts["changed_next_scale"]} случаях замена следующего коэффициента на искусственное число 123456789/7 сохранила ответ

В испытаниях пропуск внутренней даты дает STOP. При перенумерации шагов пропуск выявляет сверка с полным календарем. Обрезка самой текущей даты дает UNKNOWN. Обмен пустыми контейнерами в {verdicts["synthetic_state_swap"]} направлениях отклонен по владельцу режима до передачи префикса. Равный множитель на сигнале совместим с разными остатками и свободной кассой. Тождество будущих решений требует проверки состояний, входов на дату сигнала, правил заявок и шагов округления [испытания](prefixes.csv)

Для каждой пары «модель, режим» предусмотрен самостоятельный старт с нулевыми позициями и условными 100 000 USD. Годовой план для девяти книг содержит {total_decisions} слотов для решений и {total_transitions} переходов. Короткий контроль до 03.02.2020 включает {item["short_marks"]} оценки, {item["short_signal_checks"]} сигнала и {item["short_transitions"]} перехода на книгу. Это часть годового окна. Допуск новых решений NOT_GRANTED, доступность исторической версии индекса на момент подачи и исходы счетов UNKNOWN [план](obligations.csv)
"""


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_hashes(path, hashes):
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items())), encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = {"base": BASE, "scope": "US_2020_M04_PREP_01", "new_runs": "NOT_GRANTED",
              "yearly_outcomes": "UNKNOWN", "index_available_at_order_time": "UNKNOWN"}
    try:
        data, hashes, meta = load_inputs(root)
        write_hashes(out / "inputs.sha256", hashes)
        status.update(factor_grant=meta["grant"], factor_base=meta["base"], scale_sha256=meta["scale_sha256"])
        grid = build_calendar(data["windows"], data["sessions"])
        layout = verify_layout(data, grid)
        factors, timelines = load_scale(data["scale"], grid)
        calendar = [{"regime": regime, **value, "scale": point["scale"]}
                    for regime, timeline in timelines.items() for value, point in zip(grid, timeline, strict=True)]
        plan = obligations(grid)
        checks = prefix_checks(grid, factors, timelines)
        for name, rows in (("calendar", calendar), ("obligations", plan), ("prefixes", checks)):
            csv_write(out / f"{name}.csv", rows[0], rows)
        example = request_for(1, "2030-01-03", [
            {"t": 0, "date": "2030-01-02", "scale": "1", "signal": 1, "next_close": 0},
            {"t": 1, "date": "2030-01-03", "scale": "17/20", "signal": 0, "next_close": 1},
        ])
        write_json(out / "example.json", {"request": example, "response": adapter.process(example)})
        (out / "section.md").write_text(chapter(grid, plan, checks, layout), encoding="utf-8")
        status.update(status="OK", layout=layout, calendar_dates=len(grid), calendar_rows=len(calendar),
                      planned_books=len(plan), planned_decision_slots=sum(row["annual_decision_slots"] for row in plan),
                      planned_transitions=sum(row["annual_transitions"] for row in plan),
                      diagnostic_cases=Counter(row["case"] for row in checks),
                      diagnostic_statuses=Counter(row["status"] for row in checks))
    except Refusal as error:
        status.update(error.response)
        (out / "section.md").write_text(f"# Календарь R71\n\n{status['status']} {status['reason']}\n", encoding="utf-8")
    write_json(out / "status.json", status)
    write_hashes(out / "output.sha256", {path.name: sha256(path.read_bytes()).hexdigest() for path in out.iterdir()})
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    summary = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(summary["status"], "M04_PREPARATION", "NEW_RUNS_NOT_GRANTED")
    sys.exit(0 if summary["status"] == "OK" else 1)
