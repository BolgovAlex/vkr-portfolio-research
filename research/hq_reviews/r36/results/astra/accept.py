"""Прием одной квитанции R36 и ответ в формате R35 для Sol 1"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r36.results.astra import inputs
from research.hq_reviews.r36.results.astra.inputs import (
    FEB, HQ, JAN, ROOT, digest, evidence, read, require, source,
)


def _job(slot, bound):
    if slot["signal"] == FEB:
        return inputs.february(slot, bound)
    source.january(ROOT, slot, bound)
    forecast = source.Calendar(ROOT).check(slot)
    source.pre._matrices(bound.packet, json.loads(bound.packet.lock), forecast)
    return dict(slot=slot["slot"], model=slot["model"], signal=JAN, packet_lock_sha256=digest(bound.packet.lock))


def _bind(receipt, job, files):
    require(receipt is not None, "missing receipt", "UNKNOWN")
    require(type(receipt) is dict and receipt.keys() == {"job", "scope", "status", "files_sha256"},
            "receipt fields")
    require(type(receipt["job"]) is dict and receipt["job"] == job
            and all(type(v) is str for v in receipt["job"].values()), "receipt job mismatch")
    pins = receipt["files_sha256"]
    require(type(pins) is dict and pins == {name:digest(raw) for name,raw in files.items()},
            "receipt file hashes")
    require(type(receipt["status"]) is str and type(receipt["scope"]) is str, "receipt strings")


def _admit(receipt, signal):
    require(receipt["scope"] != "SYNTHETIC", "synthetic receipt")
    require(signal == JAN and receipt["scope"] == "ARCHIVE_TEST_ONLY", "no release for this scope")
    require(receipt["status"] == "PASS", "receipt status",
            "UNKNOWN" if receipt["status"] == "UNKNOWN" else "STOP")


def _prepare(slot, bound, job, work):
    plan = evidence.coordinator.prepare(ROOT, slot, bound, work, mode="OWN")
    require(all(plan[k] == v for k,v in job.items()) and plan["mode"] == "OWN"
            and plan["authorization"] == "NOT_GRANTED" and plan["searches"] == 0
            and plan["inventory_sha256"] == bound.inventory_sha256
            and list(plan["cases"]) == evidence.proof.CASES, "prepared job")
    return plan


def _calculate(plan, files):
    # В процесс передаем только папку задачи, модель и для M хеш описи этой папки
    folder = Path(plan["cwd"])
    (folder/"proofs").mkdir()
    for name, raw in files.items():
        (folder/"proofs"/name).write_bytes(raw)
    for path in (HQ/"r30/results/astra/check_math.py", HQ/"r31/results/astra/derive.py"):
        (folder/path.name).write_bytes(read(path))
    program = Path(__file__).with_name("calculate.py")
    (folder/program.name).write_bytes(program.read_bytes())
    seal = plan["command"][-1] if plan["model"] == "M" else ""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", program.name, plan["model"], seal],
                          cwd=folder, capture_output=True)
    if proc.returncode:
        require(proc.returncode == 2 and not proc.stdout, "isolated calculation failed")
        issue = json.loads(proc.stderr)
        require(False, issue["reason"], "UNKNOWN" if issue["status"] == "UNKNOWN" else "STOP")
    require(not proc.stderr and proc.stdout, "missing or ambiguous result")
    return proc.stdout


def accept(root, slot, bound, receipt, files, work):
    """Таблица только для январского контроля, отказ всегда без частичных количеств"""
    model, signal = (slot.get(k, "") if type(slot) is dict else "" for k in ("model", "signal"))
    meta = dict(model=model, signal=signal, authorization="NOT_GRANTED",
                scope="ARCHIVE_TEST_ONLY" if signal == JAN else "PREPARATION_ONLY")
    step = "SLOT"
    try:
        require(Path(root).resolve() == ROOT and type(slot) is dict and slot.get("path") == "nominal"
                and model in ("H", "B", "M") and signal in (JAN, FEB) and slot.get("authorization") == "NOT_GRANTED",
                "outside R36 scope")
        step = "INPUT"
        job = _job(slot, bound)
        step = "EVIDENCE"
        data = evidence._files(model, files)
        step = "BINDING"
        _bind(receipt, job, data)
        if signal == FEB and receipt["scope"] != "SYNTHETIC":
            evidence._check_binding(slot, bound, data)
        step = "AUTHORIZATION"
        _admit(receipt, signal)
        step = "PREPARE"
        work = Path(work)
        require(not work.is_symlink(), "work symlink")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            plan = _prepare(slot, bound, job, Path(tmp)/"job")
            step = "CERTIFICATES"
            raw = _calculate(plan, data)
            step = "QUANTITIES"
            counts = evidence.counts(slot, bound, raw)
            require(counts["quantities"] == plan["positions"], "incomplete table")
        return dict(meta, status="PASS", targets=raw, targets_sha256=digest(raw),
                    packet_lock_sha256=job["packet_lock_sha256"])
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError, csv.Error) as exc:
        status = getattr(exc, "status", "UNKNOWN" if isinstance(exc, FileNotFoundError) else "STOP")
        reason = exc.strerror if isinstance(exc, OSError) else getattr(exc, "reason", type(exc).__name__)
        return dict(meta, status=status if status in ("STOP", "UNKNOWN") else "STOP", step=step, reason=str(reason))
