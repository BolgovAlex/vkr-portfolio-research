"""Датированный вызов политики E или C без доступа к сессии"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any


PROOF_FILE = Path(__file__).resolve().parents[3] / "r63/results/sol_1/adapter.py"
REQUEST_FIELDS = {"op", "model", "signal", "account", "universe", "marks_cents"}
UNIVERSE_FIELDS = {"signal", "security_id", "active", "ordinal"}


def load_proof():
    spec = spec_from_file_location("r63_equal_weight_policy", PROOF_FILE)
    if spec is None or spec.loader is None:
        raise ImportError("нет загрузчика закрепленной политики E и C")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = load_proof()
ORDINALS = frozenset(str(rank) for rank in range(1, policy.ACTIVE_COUNT + 1))


def universe_at_signal(raw, signal):
    base = "request/universe"
    policy.require(isinstance(raw, list), base, "ожидается срез состава")
    known, active = set(), {}
    for row_without_validation in raw:
        row = policy.read_fields(row_without_validation, UNIVERSE_FIELDS, base, exact=True)
        sid = row["security_id"]
        policy.require(isinstance(sid, str) and sid, base, "нет идентификатора выпуска")
        key = f"{base}/{sid}"
        row_signal = policy.iso_day(row["signal"], f"{key}/signal")
        policy.require(row_signal == signal, f"{key}/signal", "состав другого сигнала")
        policy.require(sid not in known, key, "повтор выпуска")
        known.add(sid)
        policy.require(row["active"] in ("0", "1"), f"{key}/active", "ожидается 0 или 1")
        ordinal = row["ordinal"]
        if row["active"] == "0":
            policy.require(ordinal == "", f"{key}/ordinal", "ранг неактивного выпуска должен быть пустым")
            continue
        if ordinal in (None, "", "UNKNOWN"):
            raise policy.Refusal("UNKNOWN", f"{key}/ordinal", "нет ранга активного выпуска")
        policy.require(isinstance(ordinal, str) and ordinal in ORDINALS,
                       f"{key}/ordinal", "ранг вне шкалы активных выпусков")
        rank = int(ordinal)
        policy.require(rank not in active, f"{key}/ordinal", "повтор ранга активного выпуска")
        active[rank] = sid
    policy.require(len(active) == policy.ACTIVE_COUNT, base, "не хватает активных выпусков", "UNKNOWN")
    return [active[rank] for rank in sorted(active)], known


def process(request: object) -> dict[str, Any]:
    """Передать в decide только активные и удерживаемые выпуски сигнала"""
    try:
        raw = policy.read_fields(request, REQUEST_FIELDS, "request", exact=True)
        policy.require(raw["op"] == "decision", "request/op", "ожидается decision")
        signal = policy.iso_day(raw["signal"], "request/signal")
        active, known = universe_at_signal(raw["universe"], signal)
        account = policy.read_fields(raw["account"], {"model", "date", "stock"}, "request/account")
        held = policy.ids_dict(account["stock"], "request/account/stock")
        marks = policy.ids_dict(raw["marks_cents"], "request/marks_cents")
        extra = marks.keys() - (known | held.keys())
        if extra:
            raise policy.Refusal("STOP", f"request/marks_cents/{min(extra)}", "отметка неизвестного выпуска")
        needed = set(active) | held.keys()
        return policy.decide(dict(
            model=raw["model"], signal=signal, account=account, active=active,
            marks_cents={sid: marks[sid] for sid in sorted(needed & marks.keys())},
        ))
    except policy.Refusal as error:
        return dict(status=error.status, issues=[dict(key=error.key, reason=error.reason)])
