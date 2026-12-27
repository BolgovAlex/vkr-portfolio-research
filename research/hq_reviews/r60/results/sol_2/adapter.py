from copy import deepcopy
from datetime import date
from fractions import Fraction
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path, PurePosixPath
import stat
import sys


MODELS = ("H", "B", "M")
PATHS = ("nominal", "zero")
REPRESENTATIONS = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")
IDENTITY = ("path", "slot", "model", "date")
RECEIPT_FIELDS = ("task_id", *IDENTITY, "request_sha256", "manifest_sha256", "cwd", "representations")
STAGE_FIELDS = {"op", "model", "date", "forecast", "matrix_sha256", "holdings", "quotes", "state"}
PROTOCOL = "R60.1"


class Failure(ValueError):
    def __init__(self, key, reason, status="STOP", *, answer=None):
        super().__init__(reason)
        self.status = status
        self.issues = [{"key": key, "reason": reason}] if answer is None else deepcopy(answer["issues"])
        self.answer = answer


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Failure(key, reason, status)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode("utf-8")).hexdigest()


def is_refusal(answer):
    return (isinstance(answer, dict) and answer.get("status") in ("STOP", "UNKNOWN")
            and isinstance(answer.get("issues"), list) and bool(answer["issues"])
            and all(isinstance(issue, dict) and all(isinstance(issue.get(k), str) and issue[k]
                    for k in ("key", "reason")) for issue in answer["issues"]))


def checked(answer, key):
    if is_refusal(answer):
        raise Failure(key, "Зависимый шаг остановлен", answer["status"], answer=answer)
    require(isinstance(answer, dict) and answer.get("status") == "OK", key, "Неверный ответ зависимого шага")
    return deepcopy(answer)


@cache
def bridge_module():
    path = Path(__file__).resolve().parents[2] / "bridge.py"
    native = sys.modules.get("bridge")
    if native is not None and getattr(native, "__file__", None) == str(path):
        return native
    spec = spec_from_file_location("_r60_sol2_bridge", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def integer(value, key):
    require(type(value) is int and value >= 0, key, "Требуется неотрицательное целое")
    return value


def units(value, scale, key):
    require(isinstance(value, str) and bool(value.strip()), key, "Отсутствует исходная сумма", "UNKNOWN")
    amount = Fraction(value) * scale
    require(amount.denominator == 1 and amount >= 0, key, "Значение требует округления или отрицательно")
    return amount.numerator


def own_inputs(request, data, key):
    path, slot, model, signal = (request[k] for k in IDENTITY)
    require(request["op"] == "decision" and path in PATHS and model in MODELS
            and isinstance(signal, str) and date.fromisoformat(signal).isoformat() == signal
            and integer(slot, key + "/slot") > 0, key, "Неверные поля решения")
    require(data.path == path, key + "/path", "Данные другого прохода")
    account = request["account"]
    require((account["model"], account["date"]) == (model, signal), key + "/account", "Счет другой книги или даты")
    stock, marks = account["stock"], account["marks_cents"]
    require(isinstance(stock, dict) and isinstance(marks, dict) and stock.keys() == marks.keys(),
            key + "/account", "Состав счета расходится с отметками")
    cash, nav = (integer(account[name], key + "/account/" + name) for name in ("cash_micro", "nav_micro"))
    pending = sum(integer(r["amount_micro"], key + "/account/unsettled") for r in account["unsettled"])
    rights = sum(integer(r["amount_micro"], key + "/account/rights") for r in account["rights"])
    equity = sum(integer(qty, key + "/account/stock") * integer(marks[i], key + "/account/marks_cents") * 10_000
                 for i, qty in stock.items())
    require(nav == cash + pending + rights + equity, key + "/account/nav_micro", "NAV не сходится по компонентам")

    start = deepcopy(account)
    request_stage = data.inputs(start)
    require(start == account, key + "/inputs", "Подготовка изменила счет")
    require(isinstance(request_stage, dict) and request_stage.keys() == STAGE_FIELDS,
            key + "/inputs", "Подготовка должна вернуть один запрос stage")
    stage = deepcopy(request_stage)
    require((stage["op"], stage["model"], stage["date"]) == ("stage", model, signal), key + "/inputs",
            "Подготовка вернула другую операцию, книгу или дату")
    state = stage["state"]
    require((state["model"], state["signal"]) == (model, signal), key + "/state", "Состояние другой книги или даты")
    for field, expected in (("nav_usd", nav), ("settled_usd", cash), ("unsettled_usd", pending), ("rights_usd", rights)):
        require(units(state[field], 1_000_000, key + "/state/" + field) == expected,
                key + "/state/" + field, "Подготовка расходится с исходным счетом")
    stage_marks = {}
    for row in stage["quotes"]:
        security = row["security_id"]
        row_key = key + "/quotes/" + security
        require(row["signal"] == signal and security not in stage_marks, row_key, "Дубль или другая дата отметки")
        price = units(row["mark_usd"], 100, row_key)
        require(price > 0 and marks.get(security, price) == price, row_key, "Отметка расходится со своим счетом")
        stage_marks[security] = price
    seen = set()
    for row in stage["holdings"]:
        security = row["security_id"]
        row_key = key + "/holdings/" + security
        require((row["model"], row["signal"]) == (model, signal) and security in stage_marks and security not in seen,
                row_key, "Строка позиции расходится с книгой, датой или отметкой")
        require(units(row["held_shares"], 1, row_key) == stock.get(security, 0)
                and units(row["mark_usd"], 100, row_key) == stage_marks[security],
                row_key, "Изменились позиция или отметка")
        seen.add(security)
    require(set(stock) <= seen and seen == stage_marks.keys(), key + "/holdings", "Неполный состав подготовленного счета")
    return stage, stage_marks


def path_parts(name, key):
    require(isinstance(name, str) and bool(name) and "\\" not in name and "\0" not in name,
            key, "Неверное имя файла")
    relative = PurePosixPath(name)
    require(not relative.is_absolute() and relative.as_posix() == name
            and relative.parts and ".." not in relative.parts, key, "Ожидается относительный путь задачи")
    return relative.parts


def directory_id(work, key):
    info = work.lstat()
    require(stat.S_ISDIR(info.st_mode), key, "Рабочий каталог подменен")
    return info.st_dev, info.st_ino


def file_hash(work, name, key):
    path = work
    try:
        parts = path_parts(name, key)
        for i, part in enumerate(parts):
            path = path / part
            info = path.lstat()
            check = stat.S_ISREG if i == len(parts) - 1 else stat.S_ISDIR
            require(check(info.st_mode), key, "Ожидается обычный файл внутри каталога задачи")
        return sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError as error:
        raise Failure(key, "Закрепленный файл отсутствует", "UNKNOWN") from error


def check_files(work, files, key, *, missing_status="UNKNOWN"):
    require(isinstance(files, dict) and bool(files), key, "Пустая опись файлов", "UNKNOWN")
    for name, pin in sorted(files.items()):
        file_key = key + "/" + name
        require(isinstance(pin, str) and len(pin) == 64 and all(c in "0123456789abcdef" for c in pin),
                file_key, "Ожидается SHA-256 файла")
        try:
            actual = file_hash(work, name, file_key)
        except Failure as error:
            if error.status != missing_status and error.status == "UNKNOWN":
                raise Failure(file_key, str(error), missing_status) from error
            raise
        require(actual == pin, file_key, "Изменился SHA-256 файла")


def staged_manifest(work, declared, key):
    require(isinstance(declared, dict) and bool(declared), key, "Нет описи подготовленной задачи")
    seen = {p.relative_to(work).as_posix() for p in work.rglob("*") if not stat.S_ISDIR(p.lstat().st_mode)}
    unexpected = seen - declared.keys() - {"plan.json"}
    require(not unexpected, key, "В подготовленной папке есть файлы вне описи")
    check_files(work, declared, key, missing_status="STOP")
    files = dict(declared)
    if "plan.json" in seen - files.keys():
        files["plan.json"] = file_hash(work, "plan.json", key + "/plan.json")
    return files


def make_ticket(request, stage, plan, work, key):
    argv = plan["argv"]
    require(isinstance(argv, list) and argv and all(isinstance(s, str) and s and "\0" not in s
            and not PurePosixPath(s.partition("=")[2] or s).is_absolute()
            and ".." not in PurePosixPath(s.partition("=")[2] or s).parts for s in argv),
            key + "/argv", "Команда должна ссылаться на свою задачу")
    require(plan["cwd"] in (".", str(work)), key + "/cwd", "Команда ведет в другой каталог")
    files = staged_manifest(work, plan["files"], key + "/manifest")
    ticket = {"schema": PROTOCOL, **{k: request[k] for k in IDENTITY},
              "decision_sha256": digest(request), "request_sha256": digest(stage),
              "manifest_sha256": digest(files), "representations": list(REPRESENTATIONS),
              "argv": list(argv), "files": files}
    return {**ticket, "task_id": digest(ticket), "cwd": str(work)}


def check_receipt(receipt, ticket, key):
    checked(receipt, key)
    for field in RECEIPT_FIELDS:
        require(field in receipt and canonical(receipt[field]) == canonical(ticket[field]),
                key + "/" + field, "Квитанция относится к другой задаче")


def invoke(solver, stage, work, key):
    args = deepcopy(stage)
    response = solver(args, work)
    require(args == stage, key, "Обработчик изменил запрос")
    return checked(response, key)


def build_packet(data, account, verified, stage_marks, key):
    targets = verified["targets"]
    require(isinstance(targets, dict) and targets.keys() <= stage_marks.keys(), key + "/targets",
            "Цель вне подтвержденного состава")
    require(targets.keys() == stage_marks.keys(), key + "/targets", "Неполный набор подтвержденных целей", "UNKNOWN")
    for security, target in targets.items():
        target_key = key + "/targets/" + security
        integer(target["shares"], target_key)
        require(target["rule"] in ("HOLD", "CELL"), target_key, "Целая цель не подтверждена")
    owned, submitted = deepcopy(account), deepcopy(targets)
    result = checked(data.portfolio(owned, submitted), key)
    require(owned == account and submitted == targets, key, "Подготовка подачи изменила счет или цель")
    reserve = integer(result["reserve_micro"], key + "/reserve_micro")
    require(isinstance(result["orders"], list) and reserve <= account["cash_micro"], key, "Заявки или резерв вне контракта")
    return {"status": "OK", "targets": targets, "orders": result["orders"], "marks_cents": stage_marks,
            "reserve_micro": reserve, "evidence": verified["evidence"]}


def process(request, data, work, execute, save):
    """Готовит одно решение и принимает пакет только после квитанции и verify"""
    fields = {k: request.get(k) if isinstance(request, dict) else None for k in IDENTITY}
    key = "/".join(str(fields[k]) for k in ("path", "model", "date"))
    ticket = None
    phase = "request"

    def record(kind, **payload):
        try:
            save(deepcopy({"kind": "decision_" + kind, **fields, **payload}))
        except Exception as error:
            raise Failure(key + "/save", f"{type(error).__name__}: {error}") from error

    try:
        require(isinstance(request, dict), key, "Ожидается запрос решения")
        work = Path(work).absolute()
        require(not work.exists() and not work.is_symlink(), key + "/work", "Рабочий каталог уже существует")
        work = work.resolve()
        phase = "inputs"
        stage, marks = own_inputs(request, data, key)

        phase = "stage"
        role = "sol_1" if request["model"] == "M" else "astra"
        solver = bridge_module().load(role).process
        plan = invoke(solver, stage, work, key + "/stage")
        inode = directory_id(work, key + "/work")
        ticket = make_ticket(request, stage, plan, work, key)
        record("ticket", ticket=ticket, request=request, stage=stage)

        phase = "execute"
        require(callable(execute), key + "/execute", "Годовой слот NOT_GRANTED, обработчик исполнения отсутствует")
        require(directory_id(work, key + "/work") == inode, key + "/work", "Рабочий каталог подменен")
        check_files(work, ticket["files"], key + "/manifest", missing_status="STOP")
        before = deepcopy(ticket)
        receipt = execute(before)
        require(before == ticket, key + "/execute", "Обработчик изменил билет")
        record("receipt", task_id=ticket["task_id"], receipt=receipt)
        check_receipt(receipt, ticket, key + "/receipt")

        phase = "verify"
        require(directory_id(work, key + "/work") == inode, key + "/work", "Рабочий каталог подменен")
        check_files(work, ticket["files"], key + "/manifest", missing_status="STOP")
        verified = invoke(solver, {**stage, "op": "verify"}, work, key + "/verify")
        require(type(verified.get("searches")) is int and verified["searches"] == len(REPRESENTATIONS),
                key + "/verify/representations", "Нет четырех проверенных представлений", "UNKNOWN")
        evidence = verified.get("evidence")
        require(isinstance(evidence, dict) and bool(evidence), key + "/verify/evidence", "Нет описи свидетельств", "UNKNOWN")
        require(not evidence.keys() & ticket["files"].keys(),
                key + "/verify/evidence", "Опись свидетельств расходится с задачей")
        require(directory_id(work, key + "/work") == inode, key + "/work", "Рабочий каталог подменен")
        check_files(work, ticket["files"], key + "/manifest", missing_status="STOP")
        check_files(work, evidence, key + "/verify/evidence")
        record("verified", task_id=ticket["task_id"], verification=verified)

        phase = "portfolio"
        packet = build_packet(data, request["account"], verified, marks, key + "/portfolio")
        record("packet", task_id=ticket["task_id"], packet=packet)
        return packet
    except Exception as error:
        if isinstance(error, Failure):
            issue = error
        else:
            raw = getattr(error, "answer", None)
            if is_refusal(raw):
                issue = Failure(key + "/" + phase, "Отказ источника", raw["status"], answer=raw)
            else:
                status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
                issue = Failure(key + "/" + phase, f"{type(error).__name__}: {error}", status)
        result = {"status": issue.status, "issues": issue.issues}
        try:
            record("stop", phase=phase, task_id=None if ticket is None else ticket["task_id"],
                   result=result, source=issue.answer)
        except Failure as log_error:
            return {"status": "STOP", "issues": issue.issues + log_error.issues}
        return result
