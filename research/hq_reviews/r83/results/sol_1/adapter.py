"""Операции Sol 1 на вымышленных счетах R82 с проверкой необходимости отметки"""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[5]
R82_PATH = ROOT / "research/hq_reviews/r82/results/sol_1/adapter.py"
R82_SHA256 = "9f279206bc7d44e05c8a40da37acb6f2e3e0ef3f09411a94281c3f789088575e"
R82_DEPENDENCIES_SHA256 = "8edd4719e2f4ad4a5b040c3738124abd50822b08828d8ea139ca3e4410eea330"
SYNTHETIC_CODES = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))


def load_r82():
    for path, digest in ((R82_PATH, R82_SHA256), (R82_PATH.with_name("dependencies.sha256"), R82_DEPENDENCIES_SHA256)):
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ImportError(f"не совпала закрепленная версия R82 {path.name}")
    spec = spec_from_file_location("_r83_sol1_r82_adapter", R82_PATH)
    if spec is None or spec.loader is None:
        raise ImportError("не удалось загрузить принятый адаптер R82")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r82 = load_r82()
r58 = r82.r58


def check_code(sid, key):
    r58.require(isinstance(sid, str) and sid in SYNTHETIC_CODES, key,
                "код не входит в вымышленные примеры R82")


def check_rows(rows, key):
    r58.require(isinstance(rows, list), key, "ожидается список записей")
    for row in rows:
        check_code(r58.object_value(row, key).get("security_id"), key)


def checked_targets(raw, order, key):
    targets = r58.object_value(raw, key)
    extra = sorted(targets.keys() - set(order))
    r58.require(not extra, key, "цель вне состава решения")
    for sid in order:
        item = f"{key}/{sid}"
        target = targets.get(sid)
        r58.require(target is not None, item, "нет подтвержденной цели", "UNKNOWN")
        r82.fields(target, {"shares", "rule"}, item)
        r58.require(target["rule"] != "UNKNOWN", item, "целевое количество не доказано", "UNKNOWN")
        r82.amount(target["shares"], item + "/shares")
    return targets


def decision(request, model, year, signal, slot, key):
    opening = request["next_session"]
    r58.require(opening == slot["next_session"], key + "/next_session", "следующая сессия отличается от расписания")
    raw_account = r82.fields(request["account"], r82.ACCOUNT_FIELDS, key + "/account")
    for field in ("stock", "marks_cents"):
        for sid in r58.object_value(raw_account[field], f"{key}/account/{field}"):
            check_code(sid, f"{key}/account/{field}/{sid}")
    for field in ("unsettled", "rights"):
        check_rows(raw_account[field], f"{key}/account/{field}")
    account = r82.account_at_signal(raw_account, model, year, signal, key + "/account")
    active = request["active"]
    r58.require(isinstance(active, list) and len(active) == 16, key + "/active", "нужны 16 активных выпусков")
    for sid in active:
        check_code(sid, key + "/active")
    r58.require(len(set(active)) == len(active), key + "/active", "повтор активного выпуска")
    order = active + sorted(account.stock.keys() - set(active))
    raw = r58.object_value(request["marks_cents"], key + "/marks_cents")
    for sid in raw:
        check_code(sid, f"{key}/marks_cents/{sid}")

    is_prepare = request["op"] == "prepare"
    targets = None if is_prepare else checked_targets(request["targets"], order, key + "/targets")
    marks = {}
    for sid in order:
        item = f"{key}/marks_cents/{sid}"
        needed = targets is None or sid in account.stock or targets[sid]["shares"] > 0
        cents = r82.amount(raw.get(sid), item, 1) if needed else None
        r58.require(sid not in account.marks or account.marks[sid] == cents,
                    item, "отметки счета и сигнала расходятся")
        marks[sid] = r58.Mark(cents, opening, "")
    market = r58.Signal(tuple(active), frozenset(order), marks)
    if targets is None:
        prepared = r58.prepare(model, signal, market, account, marks)
        return {name: prepared[name] for name in ("state", "holdings", "quotes")}
    return r58.packet(targets, market, account, marks, key + "/targets")


def process(request, work=None) -> dict[str, Any]:
    """Принять прежний запрос R82 и проверить зависимость от цены на текущем шаге"""
    try:
        model, year, signal, slot, key = r82.check_context(request)
        if request["op"] in ("stage", "verify"):
            check_rows(request["holdings"], key + "/holdings")
            check_rows(request["quotes"], key + "/quotes")
            forecast = r58.object_value(request["forecast"], key + "/forecast")
            r58.require("ids" in forecast, key + "/forecast/ids", "нет списка выпусков", "UNKNOWN")
            r58.require(isinstance(forecast["ids"], list), key + "/forecast/ids", "ожидается список выпусков")
            for sid in forecast["ids"]:
                check_code(sid, key + "/forecast/ids")
            return r82.stage_operation(request, work, year, signal, key)
        r58.require(work is None, key + "/work", "каталог допустим только для stage и verify")
        return {"status": "OK", **decision(request, model, year, signal, slot, key)}
    except r58.Refusal as error:
        return {"status": error.status, "issues": [error.issue]}
    except r82.r59.Refusal as error:
        return r82.r59.issue_response(error)
    except (OSError, ValueError, TypeError) as error:
        reason = error.strerror if isinstance(error, OSError) else str(error)
        return {"status": "STOP", "issues": [{"key": "request/work", "reason": reason or type(error).__name__}]}
