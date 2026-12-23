"""Документ решения R30. Совпадение математической задачи не разрешает запуск"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r30.results.astra.contract import (
    Refusal as PriorRefusal, coordinator, digest, encode, identity, require,
)

FIELDS = ("ledger_sha256", "bound_sha256", "packet_lock_sha256")
CASES = [f"{i}/{r}" for i in ("separate", "once") for r in ("exact", "binary64")]


class Refusal(PriorRefusal):
    def __init__(self, key, stage, reason, status="STOP", math_status="NOT_RUN", count=0):
        self.stage, self.math_status, self.certificates = stage, math_status, count
        super().__init__(key, reason, status)


def _math(job, evidence, work, key):
    names = ("certificates.json",) if job["model"] == "M" else ("candidate.json", "proof.json")
    if evidence is None or not Path(evidence).exists():
        raise Refusal(key, "EVIDENCE", "no evidence", "UNKNOWN", "UNKNOWN")
    folder = Path(evidence)
    if folder.is_symlink() or not folder.is_dir():
        raise Refusal(key, "EVIDENCE", "expected evidence directory")
    copies = Path(job["cwd"]) / "proofs"
    copies.mkdir()
    for name in names:
        file = folder / name
        if not file.is_file():
            raise Refusal(key, "EVIDENCE", "missing "+name, "UNKNOWN", "UNKNOWN")
        if file.is_symlink():
            raise Refusal(key, "EVIDENCE", "symlink")
        (copies / name).write_bytes(file.read_bytes())
    # Только численная проверка в каталоге, который создала подготовка R29
    seal = job["command"][-1] if job["model"] == "M" else ""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(Path(__file__).with_name("check_math.py").resolve()),
                           job["model"], job["signal"], seal], cwd=work, capture_output=True)
    require(proc.returncode == 0, key, "isolated certificate check failed")
    result = json.loads(proc.stdout)
    accepted = result["accepted"]
    require(accepted == CASES[:len(accepted)], key, "representation order")
    if result["status"] != "PASS":
        raise Refusal(key, "MATH", result["reason"], result["status"], result["status"], len(accepted))
    require(accepted == CASES, key, "incomplete mathematical check")


def _run(root, slot, packet, evidence, work, mode, *, math_only):
    stage, key, math_status, count = "INPUT", (), "NOT_RUN", 0
    try:
        require(isinstance(slot, dict), key, "CSV slot required")
        slot = dict(slot)
        key = identity(slot)
        work = Path(work)
        require(not work.is_symlink(), key, "work symlink")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as temp:
            path = Path(temp)
            job = coordinator.prepare(root, slot, packet, path / "job", mode=mode)
            require(job["authorization"] == "NOT_GRANTED" and job["searches"] == 0, key, "budget")
            stage = "MATH"
            _math(job, evidence, path / "job", key)
            math_status, count = "PASS", 4
            if math_only:
                return dict(key=key, math_status=math_status, certificates=count, authorization="NOT_GRANTED")
            if mode != "REPLAY":
                raise Refusal(key, "AUTHORIZATION", "NOT_GRANTED", "STOP", math_status, count)

            # Полный контроль R29, включая исходное представление, происхождение и проверку количеств
            stage = "REPLAY"
            audit = coordinator.verify(root, slot, packet, evidence, path / "checked", mode=mode)
            targets = (path / "checked/targets.csv").read_bytes()
            require(all(job[k] == audit[k] for k in (*FIELDS, "model", "signal", "slot", "path", "mode"))
                    and audit["searches"] == 0 and audit["certificates"] == 4
                    and audit["targets"] == job["positions"] and digest(targets) == audit["targets_sha256"],
                    key, "replay receipt")
            decision = encode(dict(slot=slot, mode=mode, **{k: audit[k] for k in FIELDS},
                                   targets_sha256=digest(targets)))
            return dict(targets=targets, decision=decision, decision_sha256=digest(decision))
    except Refusal:
        raise
    except (PriorRefusal, ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else getattr(exc, "reason", str(exc))
        if stage == "MATH":
            math_status = "STOP"
        raise Refusal(key, stage, reason, getattr(exc, "status", "STOP"), math_status, count) from exc


def check_math(root, slot, packet, evidence, work, *, mode):
    """Проверить четыре представления. Возвращает только статус без количеств и документа"""
    return _run(root, slot, packet, evidence, work, mode, math_only=True)


def verify(root, slot, packet, evidence, work, *, mode):
    """Вернуть три поля передачи только при полном подтверждении REPLAY"""
    return _run(root, slot, packet, evidence, work, mode, math_only=False)
