"""Один шаг OWN. В R31 разрешен только тест с переданными свидетельствами"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r31.results.astra import state
from research.hq_reviews.r31.results.astra.contract import (
    Calendar, Refusal, coordinator, digest, encode, identity, journal, proof, require,
)

# Архивная ветка сохраняет прежнюю сигнатуру и все проверки R30
verify = proof.verify


class Stopped(Refusal):
    def __init__(self, report):
        self.report = report
        key = tuple(report[k] for k in ("path", "model", "signal", "slot"))
        super().__init__(key, report["reason"], report["step_status"])


def _report(slot, scope):
    names = ("slot", "path", "model", "signal", "previous_slot")
    labels = {k: slot.get(k, "") for k in names} if isinstance(slot, dict) else dict.fromkeys(names, "")
    return dict(labels, scope=scope, authorization="NOT_GRANTED", searches=0, submission="STOP",
                input_status="NOT_RUN", certificate_status="NOT_RUN", provenance_status="NOT_RUN",
                step_status="STOP", stage="GATE", reason="", last_confirmed_date="", last_confirmed_slot="",
                cases=[], exit_code=None, certificates=0, decision_issued=False)


def _validate_response(reply, request, report, job, temp):
    key = identity(request["begin"]["slot"])
    require(reply is not None, key, "missing response", "UNKNOWN")
    require(type(reply) is dict and set(reply) == {"attempt_sha256", "begin_sha256", "exit_code", "files"},
            key, "response fields")
    require(type(reply["exit_code"]) is int, key, "exit code")
    report["exit_code"] = reply["exit_code"]
    files = reply["files"]
    require(type(files) is dict and all(type(k) is str and type(v) is bytes for k,v in files.items()),
            key, "evidence bytes")
    report["files"] = {name: digest(raw) for name,raw in sorted(files.items())}
    report["evidence_sha256"] = digest(encode(report["files"]))
    report.update(provenance_status="STOP", response_binding="STOP")
    require(all(reply[k] == request[k] for k in ("attempt_sha256", "begin_sha256")),
            key, "foreign response binding")
    # Метка связывает ответ с тестом, происхождение от реального запуска не установлено
    report.update(provenance_status="UNKNOWN", response_binding="PASS")
    require(report["exit_code"] == 0, key, "nonzero exit code")
    report["stage"] = "CERTIFICATES"
    allowed = {"certificates.json"} if job["model"] == "M" else {"candidate.json", "proof.json"}
    require(files.keys() <= allowed, key, "unexpected file or supplied targets")
    require(files.keys() == allowed, key, "missing evidence", "UNKNOWN")
    evidence = temp / "evidence"
    evidence.mkdir()
    for name, raw in files.items():
        (evidence / name).write_bytes(raw)
    workspace = Path(job["cwd"])
    proof._math(job, evidence, workspace, key)
    report.update(certificate_status="PASS", certificates=4, cases=proof.CASES.copy(), stage="QUANTITIES")
    require(all(digest((workspace / "proofs" / name).read_bytes()) == sha
                for name,sha in report["files"].items()), key, "changed proof")
    seal = job["command"][-1] if job["model"] == "M" else ""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(Path(__file__).with_name("derive.py").resolve()),
                           job["model"], seal], cwd=workspace, capture_output=True)
    require(proc.returncode == 0, key, "quantity worker")
    result = json.loads(proc.stdout)
    require(result["status"] == "PASS", key, result.get("reason", "quantity proof"), result["status"])
    require(result["size"] == job["positions"] and journal._hash(result["targets_sha256"]),
            key, "quantity coverage")
    report.update(size=result["size"], targets_sha256=result["targets_sha256"])


def _execute(root, folder, slot, packet, attempt_sha256, previous_sha256, prefix_sha256, environment, runner, report):
    report["stage"] = "INPUT"
    forecast = Calendar(root).check(slot)
    key = identity(slot)
    saved, budget = state.resume(folder, attempt_sha256, environment, prefix_sha256, slot, previous_sha256, report)
    require(environment == coordinator.environment(root), key, "runtime or threads")
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        job = coordinator.prepare(root, slot, packet, temp / "job", mode="OWN")
        require(job["environment"] == environment and job["authorization"] == "NOT_GRANTED"
                and job["searches"] == 0, key, "preparation contract")
        inputs = {k: job[k] for k in (*proof.FIELDS, "hashes", "matrices")}
        entry = dict(event="BEGIN", slot=slot, mode="OWN", inputs=inputs,
                     previous_sha256=previous_sha256, remaining=budget)
        journal._inputs(entry, slot, forecast, previous_sha256, budget, coordinator.intake.Catalog(root))
        report.update(input_status="PASS", previous_sha256=previous_sha256, remaining=budget,
                      inventory={k: job[k] for k in proof.FIELDS}, stage="BEGIN")
        begin_sha, pending = state.begin(folder, saved, entry)
        report.update(begin_sha256=begin_sha, stage="RESPONSE")
        request = dict(scope="TEST_ONLY", authorization="NOT_GRANTED", attempt_sha256=attempt_sha256,
                       begin_sha256=begin_sha, begin=entry)
        try:
            # Передаем копию без команды запуска и без пути к каталогу проверки
            reply = runner(json.loads(encode(request)))
            require(digest((folder / "state.json").read_bytes()) == pending, key, "changed pending BEGIN")
            _validate_response(reply, request, report, job, temp)
        except Exception as exc:
            _failure(report, exc)
            if report["exit_code"] is not None:
                state.finish(folder, saved, report)
            raise Stopped(report) from exc
        report.update(step_status="PASS", stage="END", last_confirmed_date=slot["signal"],
                      last_confirmed_slot=slot["slot"])
        report["prefix_sha256"] = state.finish(folder, saved, report)
        return report


def _failure(report, exc):
    status = getattr(exc, "status", "STOP")
    detail = exc.reason if isinstance(exc, Refusal) else type(exc).__name__
    report.update(step_status=status, reason=detail)
    if report["stage"] == "INPUT":
        report["input_status"] = status
    elif report["stage"] == "CERTIFICATES":
        n = getattr(exc, "certificates", 0)
        report.update(certificate_status=status, certificates=n, cases=proof.CASES[:n])


def step(root, slot, packet, work, *, attempt_sha256=None, previous_sha256=None, prefix_sha256=None,
         environment=None, scope="OWN", runner=None):
    """Тест одного шага. При отказе Stopped.report содержит диагностику и последний принятый ключ"""
    report = _report(slot, scope)
    if scope != "TEST_ONLY" or not callable(runner):
        report["reason"] = "NOT_GRANTED"
        raise Stopped(report)
    with state.locked(work) as folder:
        stop = folder / "stop.json"
        if stop.exists():
            raise Stopped(json.loads(stop.read_bytes()))
        try:
            require(type(slot) is dict, "slot", "full CSV slot required")
            return _execute(Path(root).resolve(), folder, dict(slot), packet, attempt_sha256, previous_sha256,
                            prefix_sha256, json.loads(encode(environment)), runner, report)
        except Exception as exc:
            if not isinstance(exc, Stopped):
                _failure(report, exc)
            state.save(stop, report)
            raise Stopped(report) from exc
