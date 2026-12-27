import builtins
import csv
from datetime import date
from fractions import Fraction
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import zip_longest
from pathlib import Path
import sys
from types import SimpleNamespace


HQ = Path(__file__).resolve().parents[3]
MODELS = ("H", "B", "M")
PATHS = ("nominal", "zero")
STEM = "_r61_sol2_" + sha256(str(HQ).encode()).hexdigest()[:16]
PILOT_START, PILOT_SIGNAL, PILOT_END = "2019-12-31", "2020-01-31", "2020-02-03"
PILOT_PHASES = ("fills", "daily", "signals", "submitted")
KEY_FIELDS = {
    "signals": ("model", "signal", "security_id"),
    "submitted": ("model", "signal", "execution", "security_id"),
    "fills": ("model", "signal", "execution", "security_id"),
    "daily": ("book", "date"),
}
WHOLE = {"held_shares", "target", "raw", "sent", "held_at_signal", "signed_order", "archived_fill"}


def load_component(name, path, aliases=None):
    module_name = f"{STEM}_{name}"
    spec = spec_from_file_location(module_name, path)
    module = module_from_spec(spec)
    if aliases:
        def local_import(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 0 and name in aliases:
                return aliases[name]
            return builtins.__import__(name, globals, locals, fromlist, level)

        module.__dict__["__builtins__"] = {**vars(builtins), "__import__": local_import}
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


@cache
def components():
    r59 = HQ / "r59/results/sol_2"
    r60 = HQ / "r60/results/sol_2"
    walk = load_component("walk", r59 / "adapter.py")
    journal = load_component("journal", r59 / "journal.py", {"adapter": walk})
    decision = load_component("decision", r60 / "adapter.py")
    return SimpleNamespace(walk=walk, journal=journal, decision=decision)


def refusal(key, reason, status="STOP"):
    return {"status": status, "issues": [{"key": key, "reason": reason}]}


def write_custody(journal, tables):
    with (journal.folder / "tickets.jsonl").open("x", encoding="utf-8", newline="\n") as tickets, \
            (journal.folder / "receipts.jsonl").open("x", encoding="utf-8", newline="\n") as receipts:
        streams = {"decision_ticket": tickets, "decision_receipt": receipts}
        for row in tables.read_journal(journal.file):
            target = streams.get(row["kind"])
            if target is not None:
                target.write(tables.canonical(row) + "\n")


def run_path(path, slots, data, execute, out):
    """Запускает один собственный контур через выданные обработчики"""
    try:
        dest = Path(out).absolute()
        if dest.exists() or dest.is_symlink():
            return refusal(f"{path}/out", "Каталог прохода уже существует")
        dest = dest.resolve()
        used = components()
        journal = used.journal.Journal(dest, path)
    except (OSError, ValueError, TypeError, ImportError) as error:
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, ImportError)) else "STOP"
        return refusal(f"{path}/out", str(error), status)

    def call(request):
        key = f"{path}/{request['model']}/{request['date']}"
        if getattr(data, "path", None) != path:
            return refusal(key + "/path", "Обработчик данных относится к другому проходу")
        if request["op"] == "decision":
            tasks = dest / "tasks"
            tasks.mkdir(exist_ok=True)
            work = tasks / f"{request['slot']:02d}-{request['model']}-{request['date']}"
            return used.decision.process(request, data, work, execute, journal)
        try:
            return data.session(request["signal"], request["date"], request["account"], request["orders"])
        except Exception as error:
            answer = getattr(error, "answer", None)
            if used.decision.is_refusal(answer):
                return answer
            raise

    try:
        if getattr(data, "path", None) == path:
            result = used.walk.walk(path, slots, call, journal)
        else:
            result = {**refusal(f"{path}/path", "Обработчик данных относится к другому проходу"),
                      "first_signal": None, "last_common": None, "accounts": {}, "partial_accounts": {},
                      "scope": "R61_PATH"}
            journal({"kind": "stop", "path": path, "slot": None, "model": None, "date": None, **result})
    except (OSError, ValueError, TypeError) as error:
        return refusal(f"{path}/journal", str(error))
    try:
        write_custody(journal, used.journal)
        journal.finish(result)
    except (OSError, ValueError, KeyError, TypeError) as error:
        invalid = refusal(f"{path}/out", f"Ошибка итоговой записи: {error}")
        return {**result, "status": "STOP", "issues": result.get("issues", []) + invalid["issues"]}
    return result


def compare_paths(nominal, zero):
    tables = components().journal
    nominal, zero = Path(nominal), Path(zero)
    result = tables.compare_paths(nominal, zero)
    if result["status"] != "OK":
        return result
    representation = []
    for name in tables.CHECKS:
        relative = name + ".json"
        try:
            left, right = (folder.joinpath(relative).read_bytes() for folder in (nominal, zero))
        except OSError as error:
            return refusal(relative, str(error), "UNKNOWN")
        check = result["checks"][name]
        check["same_bytes"] = left == right
        if not check["same_bytes"] and check["equal"]:
            offset = next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))
            detail = {"file": relative, "table": name, "byte_offset": offset,
                      "reason": "Различается запись журнала при совпадающем составе строк"}
            representation.append(detail)
            check.update(equal=False, first_difference=detail)
    if representation:
        result["equal"] = False
        if result["first_difference"] is None:
            result["first_difference"] = representation[0]
    return result


class PilotFault(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.key = key
        self.status = status


def read_prefix(root, relative, columns, name, model, input_name):
    """Сохраняет форму CSV в пределах сравниваемого начального участка"""
    source = root / relative
    key = f"{input_name}/{relative}"
    field = "date" if name == "daily" else "signal"
    cutoff = PILOT_END if name == "daily" else PILOT_SIGNAL
    index = columns.index(field)
    records, unique = [], set()
    try:
        with source.open(encoding="utf-8", newline="") as src:
            pieces = []

            def lines():
                for line in src:
                    pieces.append(line)
                    yield line

            reader = csv.reader(lines(), strict=True)
            if tuple(next(reader, ())) != columns:
                raise PilotFault(key + "/header", "Колонки расходятся с форматом R25")
            header = "".join(pieces)
            number = 0
            first_later = None
            while True:
                pieces.clear()
                cells = next(reader, None)
                if cells is None:
                    break
                number += 1
                where = f"{key}/row/{number}"
                if len(cells) <= index:
                    raise PilotFault(where, "В строке отсутствует дата")
                stamp = cells[index]
                try:
                    valid_date = date.fromisoformat(stamp).isoformat() == stamp
                except ValueError:
                    valid_date = False
                if not valid_date:
                    raise PilotFault(where, "Неверная дата CSV")
                if stamp > cutoff:
                    first_later = first_later or stamp
                    continue
                if first_later is not None:
                    raise PilotFault(where, f"Дата {stamp} вернулась в сверяемое окно после {first_later}")
                if len(cells) != len(columns):
                    raise PilotFault(where, "Число полей расходится с заголовком")
                values = dict(zip(columns, cells, strict=True))
                ids = tuple(values[x] for x in KEY_FIELDS[name])
                if ids[0] != model or not all(ids) or ids in unique:
                    raise PilotFault(where, "Дубль, пропуск ключа или строка другой книги")
                unique.add(ids)
                records.append((values, "".join(pieces)))
    except FileNotFoundError as error:
        raise PilotFault(key, "Файл начального участка отсутствует", "UNKNOWN") from error
    except (csv.Error, UnicodeError, OSError, ValueError) as error:
        if isinstance(error, PilotFault):
            raise
        raise PilotFault(key, f"Неверный CSV или его дата: {error}") from error
    return header, records


def numeric(value, field, key):
    if value == "" and field == "limit_usd":
        return None
    try:
        amount = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise PilotFault(key, "Неверная дробь или десятичное значение") from error
    if field in WHOLE and amount.denominator != 1:
        raise PilotFault(key, "Количество требует целого числа")
    return amount


def event_stamp(name, record):
    values = record[0]
    return values[{"daily": "date", "fills": "execution"}.get(name, "signal")]


def pilot_pairs(folder, pilot):
    tables = components().journal.HEADERS
    events, header_forms, daily_ref = [], [], {}
    for model in MODELS:
        for name, columns in tables.items():
            relative = f"{model}/{name}.csv"
            h_ref, expected = read_prefix(pilot, relative, columns, name, model, "pilot")
            h_out, actual = read_prefix(folder, relative, columns, name, model, "path")
            if h_ref != h_out:
                header_forms.append(relative)
            if name == "signals" and {r["signal"] for r, _ in expected} != {PILOT_START, PILOT_SIGNAL}:
                raise PilotFault("pilot/" + relative, "В эталоне нужны оба решения")
            if name == "daily":
                daily_ref[model] = [r["date"] for r, _ in expected]
            for number, (a, b) in enumerate(zip_longest(expected, actual), start=1):
                when = min(event_stamp(name, row) for row in (a, b) if row is not None)
                order = (when, PILOT_PHASES.index(name), MODELS.index(model), number)
                events.append((order, name, relative, a, b))
    dates = daily_ref["H"]
    if (not dates or dates[0] != PILOT_START or dates[-1] != PILOT_END or dates != sorted(dates)
            or any(daily_ref[m] != dates for m in MODELS)):
        raise PilotFault("pilot/daily", "Эталонные книги не имеют общего начального календаря")
    return sorted(events, key=lambda event: event[0]), header_forms


def compare_pilot(folder, pilot):
    """Точная сверка двух решений и общих закрытий до 03.02.2020"""
    result = {"status": "OK", "requested_end": PILOT_END, "matched_daily_through": None,
              "matched_rows": 0, "files_compared": 0, "first_difference": None,
              "representation": {"headers": [], "numeric_cells": 0, "csv_rows": 0, "first": None}}
    confirmed_daily = {}
    try:
        events, headers = pilot_pairs(Path(folder), Path(pilot))
        result["files_compared"] = len(MODELS) * len(KEY_FIELDS)
        forms = result["representation"]
        forms["headers"] = headers
        for (when, _, model_index, number), name, relative, a, b in events:
            model = MODELS[model_index]
            key = f"{relative}/{when}/row/{number}"
            expected, actual = (r[0] if r else None for r in (a, b))
            result["first_difference"] = {"file": relative, "date": when, "model": model, "row": number}
            if a is None or b is None:
                result["first_difference"].update(pilot=expected, path=actual)
                raise PilotFault(key, "Различается состав строк")
            ids = KEY_FIELDS[name]
            if any(expected[k] != actual[k] for k in ids):
                result["first_difference"].update(pilot={k: expected[k] for k in ids},
                                                  path={k: actual[k] for k in ids})
                raise PilotFault(key, "Различается ключ или порядок строки")
            forms_here = []
            for field, ea in expected.items():
                eb = actual[field]
                if field in WHOLE or field.endswith("_usd"):
                    na, nb = numeric(ea, field, key + "/" + field), numeric(eb, field, key + "/" + field)
                    same = na == nb
                    if same and ea != eb:
                        forms_here.append((field, ea, eb))
                else:
                    same = ea == eb
                if not same:
                    result["first_difference"].update(field=field, pilot=ea, path=eb)
                    raise PilotFault(key + "/" + field, "Различается значение поля")
            forms["numeric_cells"] += len(forms_here)
            if forms_here and forms["first"] is None:
                field, ea, eb = forms_here[0]
                forms["first"] = {**result["first_difference"], "field": field, "pilot": ea, "path": eb}
            if expected == actual and a[1] != b[1]:
                forms["csv_rows"] += 1
                if forms["first"] is None:
                    forms["first"] = {**result["first_difference"], "field": "csv"}
            result["matched_rows"] += 1
            if name == "daily":
                confirmations = confirmed_daily.setdefault(when, set())
                confirmations.add(model)
                if len(confirmations) == len(MODELS):
                    result["matched_daily_through"] = when
        result["first_difference"] = None
        return result
    except PilotFault as error:
        return {**result, **refusal(error.key, str(error), error.status)}
