"""Прием четырех доказательств, целые цели только для контрольного входа января"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r35.results.astra import source
from research.hq_reviews.r35.results.astra.source import JAN, FEB, HQ, SPEC, digest, read, require

EMIT = HQ / "r32/results/astra/emit.py"
DERIVE = HQ / "r31/results/astra/derive.py"
for path in (HQ / "r30/results/astra/proof.py", HQ / "r32/results/astra/example.py"):
    read(source.ROOT, path)
from research.hq_reviews.r30.results.astra import proof
from research.hq_reviews.r30.results.astra.contract import coordinator, identity
from research.hq_reviews.r32.results.astra.example import counts


def _files(model, files):
    allowed = {"certificates.json"} if model == "M" else {"candidate.json", "proof.json"}
    require(files is not None, "no evidence", "UNKNOWN")
    require(type(files) is dict and all(type(k) is str and type(v) is bytes for k,v in files.items()),
            "expected file names and bytes")
    require(files.keys() <= allowed, "unexpected file or supplied targets")
    require(files.keys() == allowed and all(files.values()), "missing evidence", "UNKNOWN")
    return dict(files)


def _check_binding(slot, bound, files):
    # На 28.02 проверяем только заявленную принадлежность. Совпадение не доказывает результат
    if slot["model"] == "M":
        doc = json.loads(files["certificates.json"])
        require((doc.get("model"), doc.get("signal")) == ("M", FEB), "foreign book or date")
        records = doc["cases"]
        require(set(records) == set(proof.CASES), "representation keys")
        groups = [[records[k] for k in proof.CASES]]
    else:
        groups = [json.loads(files[k]) for k in ("candidate.json", "proof.json")]
    matrices = json.loads(bound.packet.lock)["matrices"]
    for group in groups:
        require(type(group) is list and len(group) == 4, "representation count")
        for key,row in zip(proof.CASES, group, strict=True):
            mode, current = key.split("/")
            if slot["model"] != "M":
                require((row["interp"], row["current"]) == (mode, current), "representation order")
            require(row["matrix_sha256"] == matrices[mode]["matrix_sha256"], "foreign forecast matrix")


def _math(root, job, files, folder, key):
    evidence = folder / "evidence"
    evidence.mkdir()
    for name, raw in files.items():
        (evidence/name).write_bytes(raw)
    workspace = Path(job["cwd"])
    read(root, HQ / "r30/results/astra/check_math.py")
    proof._math(job, evidence, workspace, key)
    require(all((workspace/"proofs"/name).read_bytes() == raw for name,raw in files.items()),
            "proof bytes changed")


def _quantities(root, job, slot, bound):
    require(slot["signal"] == job["signal"] == JAN and slot["slot"] in ("4", "5", "6"),
            "January quantities only")
    for path in (DERIVE, EMIT):
        read(root, path)
    seal = job["command"][-1] if job["model"] == "M" else ""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(root/EMIT), job["model"], seal],
                          cwd=job["cwd"], capture_output=True)
    require(proc.returncode == 0, "R31 quantity verification")
    raw = proc.stdout
    checked = counts(slot, bound, raw)
    require(checked["quantities"] == job["positions"], "quantity coverage")
    return raw


def check(root, slot, bound, files, work):
    """Вернуть точные байты контрольной таблицы либо отказ без количеств и частичной выдачи"""
    model, signal = (slot.get(k, "") if type(slot) is dict else "" for k in ("model", "signal"))
    scope = "ARCHIVE_TEST_ONLY" if signal == JAN else "PREPARATION_ONLY"
    meta = dict(model=model, signal=signal, scope=scope, authorization="NOT_GRANTED")
    step = "SLOT"
    try:
        root = Path(root).resolve()
        require(root == source.ROOT, "repository root")
        require(type(slot) is dict and model in ("H", "B", "M") and slot.get("path") == "nominal"
                and slot.get("authorization") == "NOT_GRANTED" and signal in (JAN, FEB), "outside R35 scope")
        step = "INPUT"
        if signal == FEB:
            source.february(root, slot, bound)
        else:
            source.january(root, slot, bound)
        step = "EVIDENCE"
        data = _files(model, files)
        if signal == FEB:
            step = "BINDING"
            _check_binding(slot, bound, data)
            return dict(meta, status="STOP", step="AUTHORIZATION", reason="PREPARATION_ONLY, no February release")
        step = "PREPARE"
        work = Path(work)
        require(not work.is_symlink(), "work symlink")
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work) as name:
            folder = Path(name)
            job = coordinator.prepare(root, slot, bound, folder/"job", mode="OWN")
            require(job["authorization"] == "NOT_GRANTED" and job["searches"] == 0 and job["mode"] == "OWN"
                    and list(job["cases"]) == proof.CASES and job["packet_lock_sha256"] == digest(bound.packet.lock)
                    and job["inventory_sha256"] == bound.inventory_sha256, "prepared input differs")
            step = "CERTIFICATES"
            _math(root, job, data, folder, identity(slot))
            step = "ARCHIVE_BINDING"
            archive = coordinator.ARCHIVE / "decisions" / (model+"_"+JAN)
            require(all(digest(raw) == SPEC["sha256"][str(archive/file)] for file,raw in data.items()),
                    "certificate bytes differ from January archive")
            step = "QUANTITIES"
            targets = _quantities(root, job, slot, bound)
            target_pin = digest(targets)
            step = "CONTROL"
            require(target_pin == SPEC["sha256"][str(archive/"targets.csv")], "January target hash mismatch")
            return dict(meta, status="PASS", targets=targets, targets_sha256=target_pin,
                        packet_lock_sha256=job["packet_lock_sha256"])
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, OSError, csv.Error) as exc:
        status = getattr(exc, "status", "UNKNOWN" if isinstance(exc, FileNotFoundError) else "STOP")
        reason = exc.strerror if isinstance(exc, OSError) else getattr(exc, "reason", type(exc).__name__)
        return dict(meta, status=status if status in ("STOP", "UNKNOWN") else "STOP", step=step, reason=str(reason))
