"""Подготовка вымышленных счетов США на календарях R82, по адаптеру Sol 1 R81"""

import csv
from datetime import date
from functools import cache
from hashlib import sha256
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from typing import Any


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
ROUND = Path("research/hq_reviews/r82")
R58 = ROUND.parent / "r58/results/sol_1"
R59 = ROUND.parent / "r59/results/sol_1"
START_CASH = 100_000_000_000
YEARS = ("2019", "2021")
SYNTHETIC_ID = re.compile(r"(?:CUSIP\.ZZ[0-9]{7}|SYNTHETIC_[A-Za-z0-9_]+)")
COMMON = {"op", "model", "year", "signal", "date", "synthetic"}
ACCOUNT_INPUTS = {"account", "active", "marks_cents", "next_session"}
STAGE_INPUTS = {"state", "holdings", "quotes", "forecast", "matrix_sha256"}
FORECAST_FIELDS = {"signal", "ids", "forecasts", "intervals", "ranks",
                   "training_dates", "last_train_exit", "weight"}
ACCOUNT_FIELDS = {"model", "date", "cash_micro", "nav_micro", "unsettled",
                  "rights", "stock", "marks_cents"}


@cache
def dependency_hashes():
    pairs = [line.split(maxsplit=1) for line in (HERE / "dependencies.sha256").read_text().splitlines()]
    return {Path(path): digest for digest, path in pairs}


def pinned_read(relative, root=ROOT):
    raw = (root / relative).read_bytes()
    if sha256(raw).hexdigest() != dependency_hashes().get(relative):
        raise ValueError(f"не совпал SHA-256 зависимости {relative}")
    return raw


def load_source(path):
    name = "_r82_sol1_" + sha256(str(path).encode()).hexdigest()[:16]
    if name not in sys.modules:
        spec = spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(f"не удалось загрузить {path.name}")
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
    return sys.modules[name]


# Поиск и пусковая программа здесь только сверяются по байтам
for source_path in dependency_hashes():
    if source_path.is_relative_to(R58) or source_path.is_relative_to(R59):
        pinned_read(source_path)
r58 = load_source(ROOT / R58 / "adapter.py")
r59 = load_source(ROOT / R59 / "adapter.py")
if not r59.__package__:
    raise ImportError("R59 не зарегистрировал пакет проверки")
scenarios = import_module(r59.__package__ + ".solver.scenarios")
r59_account = import_module(r59.__package__ + ".solver.account")


@cache
def calendar_dates():
    raw = pinned_read(ROUND / "shared/calendar.csv")
    rows = list(csv.DictReader(StringIO(raw.decode("utf-8"), newline="")))
    index = {(row["year"], row["date"]): row for row in rows}
    r58.require(len(index) == len(rows) and {row["year"] for row in rows} == set(YEARS),
                "calendar", "повтор даты или посторонний старт")
    return index


def calendar_for(year):
    return [dict(row) for (start, _), row in sorted(calendar_dates().items()) if start == year]


@cache
def schedule():
    raw = pinned_read(ROUND / "shared/schedule.csv")
    rows = list(csv.DictReader(StringIO(raw.decode("utf-8"), newline="")))
    index = {(row["year"], row["signal"]): row for row in rows}
    r58.require(len(index) == len(rows) == 24 and {row["year"] for row in rows} == set(YEARS),
                "schedule", "ожидаются 24 уникальных окна двух стартов")
    for year in YEARS:
        calendar = calendar_for(year)
        key = f"{year}/calendar"
        start, end = f"{int(year) - 1}-12-31", f"{year}-12-31"
        r58.require(calendar[0]["date"] == start and calendar[-1]["date"] == end
                    and len(calendar) == (date.fromisoformat(end) - date.fromisoformat(start)).days + 1,
                    key, "неполный календарный отрезок")
        for row in calendar:
            r58.iso_day(row["date"], key)
            r58.require(start <= row["date"] <= end
                        and all(row[name] in ("0", "1") for name in ("trading", "settlement", "signal")),
                        key, "дата или флаг вне шкалы старта")
        trading = [row["date"] for row in calendar if row["trading"] == "1"]
        signals = [row["date"] for row in calendar if row["signal"] == "1"]
        windows = sorted((row for row in rows if row["year"] == year), key=lambda row: row["signal"])
        r58.require(len(trading) == 253 and len(signals) == 12 and [row["signal"] for row in windows] == signals
                    and set(signals) <= set(trading) and signals[0] == start,
                    key, "сигналы или торговая шкала не совпадают с календарем")
        for slot, (row, close) in enumerate(zip(windows, signals[1:] + [end], strict=True), 1):
            signal = row["signal"]
            position = trading.index(signal)
            r58.require(position + 1 < len(trading) and row["next_session"] == trading[position + 1]
                        and row["end"] == close and close in trading and row["slot"] == str(slot),
                        f"{year}/{signal}/schedule", "не совпала граница окна")
    return index


def fields(raw, expected, key, optional=()):
    raw = r58.object_value(raw, key)
    extra = sorted(raw.keys() - expected - set(optional))
    r58.require(not extra, key, "лишние поля: " + ", ".join(extra))
    missing = sorted(expected - raw.keys())
    r58.require(not missing, key, "нет полей: " + ", ".join(missing), "UNKNOWN")
    return raw


def synthetic_id(value, key):
    r58.require(isinstance(value, str) and SYNTHETIC_ID.fullmatch(value),
                key, "нужен идентификатор вымышленного выпуска")


def amount(value, key, minimum=0):
    r58.require(value is not None, key, "нет значения", "UNKNOWN")
    return r58.amount(value, key, minimum)


def origin_span(year):
    start = f"{int(year) - 1}-12-31"
    end = max(row["end"] for (start_year, _), row in schedule().items() if start_year == year)
    return start, end


def check_calendar(rows, year, key):
    r58.require(isinstance(rows, list), key, "календарь должен быть списком строк")
    seen = set()
    for row in rows:
        fields(row, {"year", "date", "trading", "settlement", "signal"}, key)
        day = r58.iso_day(row["date"], key)
        r58.require(day not in seen and row == calendar_dates().get((year, day)),
                    f"{key}/{day}", "повтор или несовпадение с календарем старта")
        seen.add(day)
    r58.require(seen == {day for start, day in calendar_dates() if start == year},
                key, "календарь данного старта передан не полностью", "UNKNOWN")


def check_context(request):
    request = r58.object_value(request, "request")
    op = request.get("op")
    r58.require(op in ("prepare", "packet", "stage", "verify"), "op", "неизвестная операция")
    stage = op in ("stage", "verify")
    extra = STAGE_INPUTS if stage else ACCOUNT_INPUTS
    if op == "packet":
        extra = extra | {"targets"}
    fields(request, COMMON | extra, "request", ("calendar",))
    r58.require(request["synthetic"] is True, "synthetic", "только вымышленные состояния")
    model, year = request["model"], request["year"]
    r58.require(model in (("M",) if stage else r58.MODELS), "model", "книга вне области операции")
    r58.require(year in YEARS, "year", "нужен отдельный старт 2019 или 2021")
    signal = r58.iso_day(request["signal"], "signal")
    key = f"{model}/{year}/{signal}"
    r58.require(request["date"] == signal, key + "/date", "дата операции отличается от сигнала")
    slot = schedule().get((year, signal))
    r58.require(slot is not None, key + "/signal", "дата не является сигналом этого старта")
    if "calendar" in request:
        check_calendar(request["calendar"], year, key + "/calendar")
    return model, year, signal, slot, key


def open_amount(rows, start, end, signal, due_field, key):
    r58.require(isinstance(rows, list), key, "нужен список денежных требований")
    seen, total = set(), 0
    for row in rows:
        fields(row, {"security_id", "origin", due_field, "amount_micro"}, key)
        sid = row["security_id"]
        synthetic_id(sid, key)
        origin = r58.iso_day(row["origin"], key + "/origin")
        item = f"{key}/{sid}/{origin}"
        identifier = (sid, origin)
        r58.require(start <= origin <= signal and identifier not in seen,
                    item, "повтор, будущая дата или дата другого старта")
        seen.add(identifier)
        due = row[due_field]
        r58.require(due is not None, item, "нет срока требования", "UNKNOWN")
        if due != "OUTSIDE":
            due = r58.iso_day(due, item)
            r58.require(origin <= due <= end and (due_field == "planned" or origin < due),
                        item, "срок до возникновения или за пределами старта")
        total += amount(row["amount_micro"], item)
    return total


def account_at_signal(raw, model, year, signal, key):
    fields(raw, ACCOUNT_FIELDS, key)
    r58.require((raw["model"], raw["date"]) == (model, signal), key, "счет другой книги или даты")
    cash = amount(raw["cash_micro"], key + "/cash_micro")
    nav = amount(raw["nav_micro"], key + "/nav_micro", 1)
    stock = r58.object_value(raw["stock"], key + "/stock")
    marks = r58.object_value(raw["marks_cents"], key + "/marks_cents")
    r58.require(stock.keys() == marks.keys(), key, "наборы позиций и отметок не совпадают")

    start, end = origin_span(year)
    if signal == start:
        r58.require(cash == nav == START_CASH and not stock and raw["unsettled"] == raw["rights"] == [],
                    key, "начальный счет требует 100000 USD свободной кассы и пустых остатков")
    equity = 0
    for sid, held in stock.items():
        item = f"{key}/{sid}"
        synthetic_id(sid, item)
        equity += amount(held, item + "/stock", 1) * amount(marks[sid], item + "/marks_cents", 1) * r58.CENT_MICRO
    unsettled = open_amount(raw["unsettled"], start, end, signal, "release", key + "/unsettled")
    rights = open_amount(raw["rights"], start, end, signal, "planned", key + "/rights")
    r58.require(nav == cash + equity + unsettled + rights, key + "/nav_micro",
                "NAV расходится с четырьмя компонентами")
    return r58.Account(cash, unsettled, rights, stock, marks, nav)


def account_operation(request, model, year, signal, slot, key):
    next_session = request["next_session"]
    r58.require(next_session == slot["next_session"], key + "/next_session",
                "следующая сессия отличается от расписания старта")
    account = account_at_signal(request["account"], model, year, signal, key + "/account")
    active = request["active"]
    r58.require(isinstance(active, list) and len(active) == scenarios.NAMES,
                key + "/active", "нужны 16 активных выпусков")
    for sid in active:
        synthetic_id(sid, key + "/active")
    r58.require(len(set(active)) == len(active), key + "/active", "повтор активного выпуска")
    order = active + sorted(account.stock.keys() - set(active))
    raw = r58.object_value(request["marks_cents"], key + "/marks_cents")
    extra = sorted(raw.keys() - set(order))
    r58.require(not extra, key + "/marks_cents", "лишняя сигнальная отметка")
    marks = {}
    for sid in order:
        item = f"{key}/marks_cents/{sid}"
        cents = amount(raw.get(sid), item, 1)
        r58.require(sid not in account.marks or account.marks[sid] == cents,
                    item, "отметки счета и сигнала расходятся")
        marks[sid] = r58.Mark(cents, next_session, "")

    market = r58.Signal(tuple(active), frozenset(order), marks)
    if request["op"] == "prepare":
        prepared = r58.prepare(model, signal, market, account, marks)
        return {name: prepared[name] for name in ("state", "holdings", "quotes")}

    targets = r58.object_value(request["targets"], key + "/targets")
    extra = sorted(targets.keys() - marks.keys())
    r58.require(not extra, key + "/targets", "цель вне состава решения")
    for sid in targets:
        item = f"{key}/targets/{sid}"
        target = targets[sid]
        r58.require(target is not None, item, "нет подтвержденной цели", "UNKNOWN")
        fields(target, {"shares", "rule"}, item)
        amount(target["shares"], item + "/shares")
    return r58.packet(targets, market, account, marks, key + "/targets")


def stage_files(work, files, plan, key):
    r59.require(not work.exists() and not work.is_symlink(), (*key, "work"), "каталог подготовки уже существует")
    with TemporaryDirectory(dir=work.parent, prefix=".r82-stage-") as directory:
        incomplete = Path(directory) / "task"
        result = r59.stage(incomplete, files, plan, key)
        r59.require(not work.exists() and not work.is_symlink(), (*key, "work"), "каталог подготовки уже существует")
        incomplete.rename(work)
    return result


def stage_operation(request, work, year, signal, key):
    r58.require(isinstance(work, Path) and not work.is_symlink(),
                key + "/work", "нужен отдельный временный каталог без ссылки")
    legacy_key = ("M", signal)
    states, holdings, quotes = [request["state"]], request["holdings"], request["quotes"]
    for rows, columns, name in ((states, r59.STATE, "state"), (holdings, r59.HOLDINGS, "holdings"),
                                (quotes, r59.MARKS, "quotes")):
        # R59 проверяет схему, здесь сохраняем порядок прогноза при записи файлов
        r59.csv_records(rows, columns, (*legacy_key, name))
    for row in holdings + quotes:
        synthetic_id(row["security_id"], key + "/security_id")
        r58.read_cents(row["mark_usd"], key + "/mark_usd")
    account = r59.parse_account(states, holdings, quotes)
    r58.require(account.signal == signal, key + "/state", "счет другого сигнала")
    totals = [r59_account.number(states[0][field], legacy_key, field) for field in r59.STATE[2:]]
    r58.require(all((value * 1_000_000).denominator == 1 for value in totals),
                key + "/state", "суммы состояния должны лежать на сетке миллионных USD")
    if signal == origin_span(year)[0]:
        r58.require(totals == [100_000, 100_000, 0, 0] and not any(account.held.values()),
                    key + "/state", "начальный счет требует 100000 USD свободной кассы и пустых остатков")

    forecast = fields(request["forecast"], FORECAST_FIELDS, key + "/forecast")
    fields(forecast["forecasts"], {"history"}, key + "/forecast/forecasts")
    r58.require(forecast["ids"] == list(account.active), key + "/quotes",
                "порядок активных отметок не совпадает с прогнозом")
    order = list(account.active) + sorted(account.held.keys() - set(account.active))
    for rows, name in ((quotes, "quotes"), (holdings, "holdings")):
        r58.require([row["security_id"] for row in rows] == order, key + "/" + name,
                    "ожидаются активные в порядке прогноза, затем выходы по коду")

    hashes = fields(request["matrix_sha256"], set(r59.INTERPOLATIONS), key + "/matrix_sha256")
    r58.require(all(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) for value in hashes.values()),
                key + "/matrix_sha256", "нужны два SHA-256 матриц")
    cases = r59.form_problem(account, forecast)
    for name in r59.CASES:
        case = cases[name]
        r59.require(case.matrix_sha256 == hashes[name.split("/")[0]], case.key, "матрица отличается от хеша запроса")
        r59.require(len(case.pivots) == 16 and min(case.pivots) > 0, case.key,
                    "нет положительной ковариации", "UNKNOWN")
        r59.require(0 <= min(case.current.values()) and sum(case.current.values()) <= 1, case.key,
                    "текущие доли вне условий R22", "UNKNOWN")

    data = {"state.csv": r59.csv_bytes(r59.STATE, ([row[field] for field in r59.STATE] for row in states)),
            "holdings.csv": r59.csv_bytes(r59.HOLDINGS, ([row[field] for field in r59.HOLDINGS] for row in holdings)),
            "marks.csv": r59.csv_bytes(r59.MARKS, ([row[field] for field in r59.MARKS] for row in quotes)),
            "forecast.json": r59.json_bytes(forecast)}
    bound = dict(model="M", date=signal, input_files={name: r59.hash_bytes(raw) for name, raw in data.items()},
                 matrix_sha256=hashes)
    files = {**data, **{name: pinned_read(R59 / name) for name in r59.RUNTIME}}
    plan = dict(schema="R59-M", model="M", date=signal, matrix_sha256=hashes, cwd=".", argv=list(r59.COMMAND),
                request_sha256=r59.hash_bytes(r59.json_bytes(bound)),
                files={name: r59.hash_bytes(raw) for name, raw in files.items()})
    if request["op"] == "stage":
        return stage_files(work, files, plan, account.key)
    return r59.verify(work, account, cases, plan)


def process(request, work=None) -> dict[str, Any]:
    """Принять снимок одного сигнала с каталогом для задачи M при необходимости"""
    try:
        model, year, signal, slot, key = check_context(request)
        if request["op"] in ("stage", "verify"):
            return stage_operation(request, work, year, signal, key)
        r58.require(work is None, key + "/work", "каталог допустим только для stage и verify")
        return {"status": "OK", **account_operation(request, model, year, signal, slot, key)}
    except r58.Refusal as error:
        return {"status": error.status, "issues": [error.issue]}
    except r59.Refusal as error:
        return r59.issue_response(error)
    except (OSError, ValueError, TypeError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        return {"status": "STOP", "issues": [{"key": "request/work", "reason": reason or type(error).__name__}]}
