"""Подготовить одну задачу Марковица и проверить четыре свидетельства без поиска"""

from hashlib import sha256
from importlib.machinery import ModuleSpec
import json
from math import isfinite
from pathlib import Path
import re
import sys
from types import ModuleType
from typing import Any


HERE = Path(__file__).resolve().parent
if not __package__:
    # Штаб может загрузить adapter.py напрямую в одном процессе с остальными ролями
    package_name = "_r59_sol_1_" + sha256(str(HERE).encode()).hexdigest()[:16]
    package = sys.modules.setdefault(package_name, ModuleType(package_name))
    setattr(package, "__path__", [str(HERE)])
    __spec__ = ModuleSpec(f"{package_name}.adapter", loader=None)
    __package__ = __spec__.parent

from .solver.account import CASES, HOLDINGS, INTERPOLATIONS, MARKS, STATE, Refusal, parse_account, require
from .solver.proof import form_problem, target_rows
from .solver.verify import check_case, check_targets
from .solver.wire import COMMAND, OUTPUT, PLAN, RUNTIME, checked_plan, csv_bytes, file_in, hash_bytes, json_bytes


def issue_response(error):
    issue = error.issue
    key = issue["key"]
    return dict(status=issue["status"], issues=[dict(key="/".join(map(str, key)), reason=issue["reason"])])


def csv_records(rows, columns, key):
    require(isinstance(rows, list), key, "ожидается список записей CSV")
    for row in rows:
        require(isinstance(row, dict) and row.keys() == set(columns) and all(isinstance(v, str) for v in row.values()),
                key, "другие поля или типы записи CSV")
    return sorted(rows, key=lambda row: row.get("security_id", ""))


def stage_input(request):
    require(isinstance(request, dict), ("request",), "ожидается объект JSON")
    signal = request.get("date")
    require(request.get("model") == "M" and isinstance(signal, str), ("request",), "ожидается книга M и дата сигнала")
    key = ("M", signal)
    needed = {"op", "model", "date", "state", "holdings", "quotes", "forecast", "matrix_sha256"}
    absent = sorted(needed - request.keys())
    require(not absent, key, "нет полей " + ", ".join(absent), "UNKNOWN")
    require(request.keys() == needed, key, "лишние поля запроса задачи")

    states = csv_records([request["state"]], STATE, (*key, "state"))
    holdings = csv_records(request["holdings"], HOLDINGS, (*key, "holdings"))
    quotes = csv_records(request["quotes"], MARKS, (*key, "quotes"))
    account = parse_account(states, holdings, quotes)
    require(account.signal == signal, (*key, "state"), "счет другого сигнала")
    forecast = request["forecast"]
    require(isinstance(forecast, dict) and isinstance(forecast.get("forecasts"), dict)
            and forecast["forecasts"].keys() == {"history"}, (*key, "forecast"), "для M нужен только прогноз history")
    hashes = request["matrix_sha256"]
    require(isinstance(hashes, dict) and hashes.keys() == set(INTERPOLATIONS)
            and all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v) for v in hashes.values()),
            (*key, "matrix_sha256"), "нужны два SHA-256 матриц")
    cases = form_problem(account, forecast)
    for name in CASES:
        case = cases[name]
        require(case.matrix_sha256 == hashes[name.split("/")[0]], case.key, "матрица отличается от хеша запроса")
        require(len(case.pivots) == 16 and min(case.pivots) > 0, case.key, "нет положительной ковариации", "UNKNOWN")
        require(0 <= min(case.current.values()) and sum(case.current.values()) <= 1, case.key,
                "текущие доли вне условий R22", "UNKNOWN")

    data = {"state.csv": csv_bytes(STATE, ([r[col] for col in STATE] for r in states)),
            "holdings.csv": csv_bytes(HOLDINGS, ([r[col] for col in HOLDINGS] for r in holdings)),
            "marks.csv": csv_bytes(MARKS, ([r[col] for col in MARKS] for r in quotes)),
            "forecast.json": json_bytes(forecast)}
    input_hashes = {name: hash_bytes(value) for name, value in data.items()}
    bound_request = dict(model="M", date=signal, input_files=input_hashes, matrix_sha256=hashes)
    files = {**data, **{name: (HERE / name).read_bytes() for name in RUNTIME}}
    plan = dict(schema="R59-M", model="M", date=signal, matrix_sha256=hashes, cwd=".", argv=list(COMMAND),
                request_sha256=hash_bytes(json_bytes(bound_request)),
                files={name: hash_bytes(value) for name, value in files.items()})
    return account, cases, files, plan


def stage(work, files, plan, key):
    require(not work.exists() and not work.is_symlink(), (*key, "work"), "каталог подготовки уже существует")
    work.mkdir()
    (work / "solver").mkdir()
    for name, raw in files.items():
        (work / name).write_bytes(raw)
    (work / PLAN).write_bytes(json_bytes(plan))
    return dict(status="OK", argv=list(COMMAND), cwd=".", files=plan["files"])


def decode_json(raw, key):
    def unique_fields(pairs):
        decoded = dict(pairs)
        require(len(decoded) == len(pairs), key, "повтор поля JSON")
        return decoded

    try:
        return json.loads(raw, object_pairs_hook=unique_fields)
    except (UnicodeError, json.JSONDecodeError):
        raise Refusal("STOP", key, "неверный JSON свидетельства") from None


def packet_targets(account, rows):
    """Перенести порядок и типы целых из R22 в targets для R58"""
    result = {}
    for model, signal, sid, rule, shares in rows:
        key = (*account.key, sid)
        require((model, signal) == account.key and sid in account.held and sid not in result, key,
                "лишний, повторный ключ или чужой счет")
        require(type(shares) is int and shares >= 0 and rule in ("CELL", "HOLD"), key, "неподтвержденное целое")
        require(sid in account.active or (shares == 0 and rule == "CELL"), key, "неполный обязательный выход")
        require(rule != "HOLD" or shares == account.held[sid] > 0, key, "удержание требует положительного остатка")
        result[sid] = dict(shares=shares, rule=rule)
    missing = sorted(account.held.keys() - result.keys())
    if missing:
        raise Refusal("UNKNOWN", (*account.key, missing[0]), "отсутствует строка целого количества")
    return dict(sorted(result.items()))


def finite_hex(value):
    try:
        return isinstance(value, str) and isfinite(float.fromhex(value))
    except (ValueError, OverflowError):
        return False


def check_search_record(candidate, witness, case):
    key = case.key
    require(isinstance(candidate, dict) and candidate.get("status") == "HYPOTHESIS"
            and type(candidate.get("search_calls")) is int and candidate["search_calls"] == 1, key,
            "нет записи об одном численном вызове")
    require(type(candidate.get("risky_active")) is bool and candidate["risky_active"] == witness.get("risky_active")
            and candidate.get("labels") == witness.get("labels"), key, "подменены метки найденной грани")
    require(type(candidate.get("iterations")) is int and 0 <= candidate["iterations"] <= 256, key,
            "другой предел итераций")
    for field in ("weights_hex", "turnover_epigraph_hex"):
        coords = candidate.get(field)
        require(isinstance(coords, dict) and coords.keys() == set(case.names) and all(finite_hex(v) for v in coords.values()),
                (*key, field), "неполная или нечисловая точка поиска")
    violation = candidate.get("max_violation_hex")
    require(isinstance(violation, str) and finite_hex(violation) and 0 <= float.fromhex(violation) <= 1e-7, key,
            "нарушен допуск линейных условий")


def verify(work, account, cases, plan):
    key = account.key
    checked_plan(work, key, plan)
    candidates_name, proof_name, targets_name = OUTPUT
    proof_raw = file_in(work, proof_name, key).read_bytes()
    report = decode_json(proof_raw, (*key, proof_name))
    require(isinstance(report, dict) and (report.get("model"), report.get("signal")) == key, key,
            "пакет свидетельств другой книги или даты")
    require(report.get("request_sha256") == plan["request_sha256"], key, "пакет получен для другого запроса")
    status = report.get("status")
    if status != "PASS":
        saved = report.get("issues")
        first = saved[0] if isinstance(saved, list) and saved and isinstance(saved[0], dict) else {}
        detail = first.get("reason", first.get("check", "пакет свидетельств еще не принят"))
        issue_key = first.get("key")
        if not isinstance(issue_key, list) or not all(isinstance(k, str) for k in issue_key):
            issue_key = list(key)
        raise Refusal("UNKNOWN" if status in (None, "UNKNOWN") else "STOP", tuple(issue_key), str(detail))
    require(report.get("issues") == [], key, "статус PASS расходится со списком причин")
    require(type(report.get("searches")) is int and report["searches"] == 4, key, "нет четырех однократных вызовов")
    records = report.get("cases")
    if not isinstance(records, dict):
        raise Refusal("UNKNOWN" if records is None else "STOP", key, "нет набора свидетельств четырех представлений")
    for name in CASES:
        require(name in records, cases[name].key, "нет свидетельства представления", "UNKNOWN")
    require(records.keys() == cases.keys(), key, "лишнее представление среди свидетельств")

    candidate_raw = file_in(work, candidates_name, key).read_bytes()
    require(hash_bytes(candidate_raw) == report.get("candidates_sha256"), (*key, candidates_name),
            "журнал численных вызовов отличается от свидетельств")
    candidates = decode_json(candidate_raw, (*key, candidates_name))
    require(isinstance(candidates, dict), key, "неверный журнал численных вызовов")
    exact = {}
    for name in CASES:
        case, record = cases[name], records[name]
        require(name in candidates, case.key, "нет записи численного вызова", "UNKNOWN")
        require(isinstance(record, dict), case.key, "неверный формат свидетельства")
        check_search_record(candidates[name], record, case)
        exact[name] = check_case(case, record)
    require(candidates.keys() == cases.keys(), key, "лишний численный вызов")
    rows, issues = target_rows(account, exact)
    if issues:
        raise Refusal("UNKNOWN", issues[0]["key"], issues[0]["reason"])
    targets_raw = file_in(work, targets_name, key).read_bytes()
    require(hash_bytes(targets_raw) == report.get("targets_sha256"), (*key, targets_name),
            "таблица целей отличается от свидетельств")
    check_targets(targets_raw, account, rows)
    evidence = {name: hash_bytes(raw) for name, raw in zip(OUTPUT, (candidate_raw, proof_raw, targets_raw), strict=True)}
    return dict(status="OK", searches=4, targets=packet_targets(account, rows), evidence=evidence)


def process(request: dict[str, Any], work: Path) -> dict[str, Any]:
    try:
        require(isinstance(request, dict) and request.get("op") in ("stage", "verify"), ("op",),
                "ожидается stage или verify")
        require(isinstance(work, Path) and not work.is_symlink(), ("work",), "ожидается отдельный каталог без ссылки")
        account, cases, files, plan = stage_input(request)
        if request["op"] == "stage":
            return stage(work, files, plan, account.key)
        return verify(work, account, cases, plan)
    except Refusal as error:
        return issue_response(error)
    except (OSError, UnicodeError, ValueError, TypeError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        return dict(status="STOP", issues=[dict(key="request/work", reason=reason or type(error).__name__)])
