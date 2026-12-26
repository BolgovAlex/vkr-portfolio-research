"""Однократный проход по искусственным заданиям с отдельным журналом"""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile

from . import attempt


SCOPE = "SYNTHETIC"
SIGNAL = "TEST"
EVIDENCE_FILES = {
    "H": {"candidate.json", "proof.json"},
    "B": {"candidate.json", "proof.json"},
    "M": {"certificates.json"},
}


def _encode(data):
    return json.dumps(data, indent=2, ensure_ascii=False).encode() + b"\n"


def _flush(file, data):
    file.write(_encode(data))
    file.flush()
    os.fsync(file.fileno())


def _save(journal, state):
    with tempfile.NamedTemporaryFile(dir=journal.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            _flush(file, state)
            file.close()
            pending.replace(journal)
        finally:
            pending.unlink(missing_ok=True)


def _decline(reason):
    return dict(status="STOP", reason=reason, scope=SCOPE, authorization=attempt.AUTH, submission="STOP")


def _finish_refusal(journal, state, job, reason):
    state["records"].append(dict(slot=job["slot"], phase="STOP", reason=reason))
    state["outcomes"][job["model"]] = dict(status="STOP", reason=reason)
    state.update(status="STOP", reason=reason)
    _save(journal, state)
    return state


def _check_fixture_work(workspace, job):
    files = attempt.workspace_files(workspace)
    attempt.require(set(files) == {"input/control.txt"} and attempt.workspace_hash(files) == job["workspace_sha256"],
                    "workspace_changed")


def _evidence_hashes(files):
    if not isinstance(files, dict) or not all(isinstance(name, str) and isinstance(raw, bytes)
                                              for name, raw in files.items()):
        return None
    return {name: attempt.digest(raw) for name, raw in files.items()}


def simulate(plan, work, journal, invoke, verify):
    """Имитировать H, B, M. Вызов принимает только тестовое задание и папку с контрольным файлом"""
    if (not isinstance(plan, dict) or plan.keys() != attempt.PLAN_KEYS
            or plan.get("scope") != SCOPE or plan.get("authorization") != attempt.AUTH
            or plan.get("submission") != "STOP" or not str(plan.get("attempt_id")).startswith("TEST_")
            or plan.get("records") != [] or type(plan.get("available_searches")) is not int
            or plan["available_searches"] != 0
            or plan.get("proposed_maximum") != attempt.MAXIMUM):
        return _decline("requires_synthetic_plan")
    try:
        attempt.validate_jobs(plan.get("jobs"), SIGNAL)
    except attempt.Refusal as error:
        return _decline(str(error))

    work, journal = Path(work), Path(journal)
    state = deepcopy(plan)
    state.update(
        status="UNKNOWN", reason="pending", remaining=dict(attempt.MAXIMUM),
        outcomes={model: dict(status="UNKNOWN", reason="not_reached") for _, model in attempt.ORDER},
        receipts={},
    )
    journal.parent.mkdir(parents=True, exist_ok=True)
    try:
        with journal.open("xb") as file:
            _flush(file, state)
    except FileExistsError:
        return _decline("repeated_start")

    for job in state["jobs"]:
        slot, model = job["slot"], job["model"]
        workdir = work / model
        try:
            _check_fixture_work(workdir, job)
        except (ValueError, OSError):
            return _finish_refusal(journal, state, job, "workspace_changed")

        family = "markowitz" if model == "M" else "kelly"
        remaining = state["remaining"]
        if remaining["calls"] < 1 or remaining[family] < 4:
            return _finish_refusal(journal, state, job, "budget_exhausted")
        remaining["calls"] -= 1
        remaining[family] -= 4
        state["records"].append(dict(slot=slot, phase="RESERVED", remaining=dict(remaining),
                                     job_sha256=attempt.digest(attempt.encode(job))))
        state["outcomes"][model] = dict(status="UNKNOWN", reason="awaiting_result")
        _save(journal, state)

        try:
            reply = invoke(dict(job), workdir)
        except (InterruptedError, KeyboardInterrupt):
            return _finish_refusal(journal, state, job, "interrupted")
        except Exception:
            return _finish_refusal(journal, state, job, "invocation_failed")

        if (not isinstance(reply, dict) or set(reply) != {"job", "returncode", "files"}
                or type(reply["returncode"]) is not int):
            return _finish_refusal(journal, state, job, "invalid_process_result")
        files = reply["files"]
        file_hashes = _evidence_hashes(files)
        matches_job = reply["job"] == job
        state["records"].append(dict(slot=slot, phase="RETURNED", returncode=reply["returncode"],
                                     matched_job=matches_job, files_sha256=file_hashes))
        _save(journal, state)
        if not matches_job:
            return _finish_refusal(journal, state, job, "foreign_job")
        if reply["returncode"] != 0:
            return _finish_refusal(journal, state, job, "process_exit_nonzero")
        try:
            _check_fixture_work(workdir, job)
        except (ValueError, OSError):
            return _finish_refusal(journal, state, job, "workspace_changed")
        if file_hashes is None or file_hashes.keys() != EVIDENCE_FILES[model] or not all(files.values()):
            return _finish_refusal(journal, state, job, "incomplete_evidence")
        try:
            valid = verify(dict(job), dict(files)) is True
        except Exception:
            valid = False
        if not valid:
            return _finish_refusal(journal, state, job, "proof_refused")

        state["receipts"][model] = dict(job=dict(job), status="PASS", scope=SCOPE, files_sha256=file_hashes)
        state["outcomes"][model] = dict(status="PASS", reason="")
        state["records"].append(dict(slot=slot, phase="ACCEPTED"))
        _save(journal, state)

    state.update(status="PASS", reason="")
    _save(journal, state)
    return state
