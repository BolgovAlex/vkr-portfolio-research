"""Датированный учебный запрос R93 с прогнозами только текущего сигнала"""

import json
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "r84" / "kit.py"
if (
    sha256(SOURCE.read_bytes()).hexdigest()
    != "aa1d1eb5699e2814f446adf38050249cda395a544e456690ec66383f1d761690"
):
    raise ImportError("формат R84")
_spec = spec_from_file_location("format84", SOURCE)
_format = module_from_spec(_spec)
_spec.loader.exec_module(_format)
METHOD, digest = _format.METHOD, _format.digest
BINDINGS = HERE / "shared" / "bindings.json"
PIN = "ecc853a5476fa5ad7534a849a6ec24c3612c6e68e94f8d04e09279ab4ca00c60"


def snapshot(year, model, signal, month, template):
    if "forecasts" in template:
        raise ValueError("R93 требует прогноз на дату, общий прогноз недопустим")
    return _format.snapshot(year, model, signal, month, dict(template, forecasts=month["forecasts"]))


def binding(snap):
    raw = BINDINGS.read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("изменена опись R93")
    key = "/".join(snap[k] for k in ("year", "signal", "model"))
    row = json.loads(raw)[key]
    if snap["synthetic"] is not True or digest(snap) != row["snapshot_sha256"]:
        raise ValueError(f"{key} вне учебного среза R93")
    return row["matrix_sha256"]


def decision(year, model, signal, month, template, account):
    snap = snapshot(year, model, signal, month, template)
    return dict(snap, op="decide", account=account, matrix_sha256=binding(snap))


def check_snapshot(request):
    """Доказательство и собственный счет остаются в ведении модуля решения"""
    snap = request.copy()
    hashes = snap.pop("matrix_sha256")
    snap.pop("account")
    if snap.pop("op") != "decide" or binding(snap) != hashes:
        raise ValueError("операция или контроль матриц R93")
