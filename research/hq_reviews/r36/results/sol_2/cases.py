"""Искусственные входы и поставщики для проверки однократного прохода"""

from copy import deepcopy
import json

from . import attempt, simulation


FAILURES = {
    "changed_file": "workspace_changed",
    "foreign_job": "foreign_job",
    "interruption": "interrupted",
    "exit_failure": "process_exit_nonzero",
    "incomplete_files": "incomplete_evidence",
    "proof_failure": "proof_refused",
}


def fixture(folder, original, name):
    """Скопировать схему пустого журнала и заменить задания тестовыми"""
    plan = deepcopy(original)
    plan.update(attempt_id=f"TEST_R36_{name}", scope=simulation.SCOPE, jobs=[])
    for slot, model in attempt.ORDER:
        workspace = folder / model
        source = workspace / "input/control.txt"
        source.parent.mkdir(parents=True)
        source.write_bytes(f"test workspace {model}\n".encode())
        plan["jobs"].append(dict(
            slot=slot, model=model, signal=simulation.SIGNAL,
            command_sha256=attempt.digest(f"test invocation {model}".encode()),
            packet_lock_sha256=attempt.digest(f"test packet {model}".encode()),
            snapshot_sha256=attempt.digest(f"test snapshot {model}".encode()),
            workspace_sha256=attempt.workspace_hash(attempt.workspace_files(workspace)),
        ))
    return plan


def evidence(job):
    return {name: attempt.encode(dict(scope=simulation.SCOPE, model=job["model"], example=name))
            for name in sorted(simulation.EVIDENCE_FILES[job["model"]])}


def exercise(plan, folder, journal, failure=None):
    if failure == "changed_file":
        (folder / "B/input/control.txt").write_bytes(b"changed input\n")
    calls, verified = [], []

    def invoke(job, workspace):
        model = job["model"]
        calls.append(model)
        state = json.loads(journal.read_bytes())
        row = state["records"][-1]
        limits = {"H": (2, 4, 4), "B": (1, 0, 4), "M": (0, 0, 0)}
        if ((row["phase"], row["slot"], row["job_sha256"]) !=
                ("RESERVED", job["slot"], attempt.digest(attempt.encode(job)))
                or tuple(row["remaining"][key] for key in ("calls", "kelly", "markowitz")) != limits[model]
                or row["remaining"]["retries"] != 0 or workspace != folder / model):
            raise AssertionError("missing_reservation_before_invocation")

        answer = dict(job=job, returncode=0, files=evidence(job))
        if model == "B":
            if failure == "foreign_job":
                answer["job"] = dict(plan["jobs"][0])
            if failure == "interruption":
                raise InterruptedError("synthetic interruption")
            if failure == "exit_failure":
                answer.update(returncode=7, files={})
            if failure == "incomplete_files":
                del answer["files"]["proof.json"]
            if failure == "proof_failure":
                answer["files"]["proof.json"] = b"bad proof"
        return answer

    def verify(job, files):
        verified.append(job["model"])
        return files == evidence(job)

    result = simulation.simulate(plan, folder, journal, invoke, verify)
    return result, calls, verified
