"""Прием комплекта одной книги и передача результата в формате R36"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r37.results.astra.inputs import (
    FEB, HQ, JAN, R36, ROOT, digest, evidence, prior, read, require,
)


def split(model, payload):
    """В квитанцию входят только математические свидетельства"""
    require(payload is not None, "missing payload", "UNKNOWN")
    require(type(payload) is dict and all(type(k) is str and type(v) is bytes for k,v in payload.items()),
            "expected file names and bytes")
    report = "candidates.json" if model == "M" else "status.json"
    files = evidence._files(model, {k:v for k,v in payload.items() if k != report})
    require(payload.get(report), "missing "+report, "UNKNOWN")
    return files


def _calculate(plan, payload):
    folder = Path(plan["cwd"])
    (folder/"proofs").mkdir()
    for name, raw in payload.items():
        (folder/"proofs"/name).write_bytes(raw)
    for path in (HQ/"r30/results/astra/check_math.py", HQ/"r31/results/astra/derive.py"):
        (folder/path.name).write_bytes(read(path))
    (folder/"isolation.py").write_bytes(read(R36/"results/astra/calculate.py"))
    program = Path(__file__).with_name("calculate.py")
    (folder/program.name).write_bytes(program.read_bytes())
    seal = plan["command"][-1] if plan["model"] == "M" else ""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", program.name, plan["model"], plan["signal"], seal],
                          cwd=folder, capture_output=True)
    if proc.returncode:
        require(proc.returncode == 2 and not proc.stdout, "isolated calculation failed")
        issue = json.loads(proc.stderr)
        require(False, issue["reason"], "UNKNOWN" if issue["status"] == "UNKNOWN" else "STOP")
    require(not proc.stderr and proc.stdout, "missing or ambiguous result")
    return proc.stdout


def verify(root, slot, bound, receipt, payload, work):
    """Только январский контроль может передать таблицу в Sol 1"""
    model, signal = (slot.get(k, "") if type(slot) is dict else "" for k in ("model", "signal"))
    meta = dict(model=model, signal=signal, authorization="NOT_GRANTED",
                scope="ARCHIVE_TEST_ONLY" if signal == JAN else "PREPARATION_ONLY")
    step = "SLOT"
    try:
        require(Path(root).resolve() == ROOT and type(slot) is dict and slot.get("path") == "nominal"
                and model in ("H", "B", "M") and signal in (JAN, FEB) and slot.get("authorization") == "NOT_GRANTED",
                "outside R37 interface")
        step = "INPUT"
        job = prior._job(slot, bound)
        step = "EVIDENCE"
        data = payload.copy() if type(payload) is dict else payload
        files = split(model, data)
        step = "BINDING"
        prior._bind(receipt, job, files)
        step = "AUTHORIZATION"
        prior._admit(receipt, signal)
        step = "PREPARE"
        work = Path(work)
        require(not work.is_symlink(), "work symlink")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            plan = prior._prepare(slot, bound, job, Path(tmp)/"job")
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
