"""Датированный вход R84 без будущих цен, состояний и целевых количеств"""
from hashlib import sha256
import json
from pathlib import Path


METHOD = {"H": "history", "M": "history", "B": "boosted_market"}
BINDINGS = Path(__file__).resolve().with_name("shared") / "bindings.json"


def digest(obj):
    raw = json.dumps(obj, ensure_ascii=True, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(raw.encode("ascii")).hexdigest()


def snapshot(year, model, signal, month, template):
    """Только поля на момент решения и заранее известная дата следующей сессии"""
    method = METHOD[model]
    forecast = dict(template, signal=signal, ids=month["active"],
                    forecasts={method: template["forecasts"][method]})
    return dict(year=year, model=model, signal=signal, date=signal, synthetic=True,
                active=month["active"], marks_cents=month["marks_cents"],
                next_session=month["next_session"], forecast=forecast)


def binding(snap):
    key = "/".join(snap[k] for k in ("year", "signal", "model"))
    row = json.loads(BINDINGS.read_bytes())[key]
    if snap["synthetic"] is not True or digest(snap) != row["snapshot_sha256"]:
        raise ValueError(f"{key} вне учебного входа R84")
    return row["matrix_sha256"]


def decision(year, model, signal, month, template, account):
    snap = snapshot(year, model, signal, month, template)
    return dict(snap, op="decide", account=account, matrix_sha256=binding(snap))


def check_snapshot(request):
    """Целостность среза, проверка собственного счета остается за модулем решения"""
    snap = request.copy()
    hashes = snap.pop("matrix_sha256")
    snap.pop("account")
    if snap.pop("op") != "decide" or binding(snap) != hashes:
        raise ValueError("операция или контроль матриц R84")
