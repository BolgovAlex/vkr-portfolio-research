"""Датированный учебный запрос R92 с новым контролем цен и прежним форматом R84"""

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
METHOD, digest, snapshot = _format.METHOD, _format.digest, _format.snapshot
BINDINGS = HERE / "shared" / "bindings.json"
PIN = "471a5524df18dfe292d6a596eea3a257fdf5c2f0ceb517b47b99f3443f3e9522"


def binding(snap):
    raw = BINDINGS.read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("изменена опись R92")
    key = "/".join(snap[k] for k in ("year", "signal", "model"))
    row = json.loads(raw)[key]
    if snap["synthetic"] is not True or digest(snap) != row["snapshot_sha256"]:
        raise ValueError(f"{key} вне учебного среза R92")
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
        raise ValueError("операция или контроль матриц R92")
