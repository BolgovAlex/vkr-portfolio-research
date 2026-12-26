"""Искусственные входы и заглушки для проверки той же последовательности"""

import json
from types import SimpleNamespace

from research.hq_reviews.r36.results.sol_2 import attempt
from research.hq_reviews.r37.results.sol_2 import fixtures as previous, single_pass as batch

from . import once


FAILURES = {
    "last_proof_refused": ("STOP", "test_last_proof_refused", ["H", "B", "M"], ["H", "B"]),
    "interruption": ("STOP", "interrupted", ["H", "B"], ["H"]),
    "targets_disagree": ("STOP", "process_targets_disagree", ["H", "B"], ["H"]),
    "missing_evidence": ("UNKNOWN", "incomplete_payload", ["H", "B"], ["H"]),
    "exit_failure": ("STOP", "process_exit_nonzero", ["H", "B"], ["H"]),
    "unprepared_last": ("STOP", "workspace_changed", [], []),
    "environment_missing": ("UNKNOWN", "runtime_unattested", [], []),
}


def fixture(root):
    return previous.fixture(root)


def exercise(work, calls, observed, failure=None):
    if failure == "unprepared_last":
        (calls["M"].directory / "unexpected.txt").write_bytes(b"synthetic extra file\n")
    trace = dict(invoked=[], verified=[], diagnosed=[])

    def invoke(argv, *, cwd, executable, env, capture_output, check):
        model = cwd.name
        trace["invoked"].append(model)
        state = json.loads((work / "journal.json").read_bytes())
        row = state["records"][-1]
        assert state["scope"] == batch.SYNTHETIC and row["phase"] == "RESERVED" and row["job"] == calls[model].job
        assert list(argv) == calls[model].description["command"] == row["command"]
        assert executable == observed.executable and capture_output and not check
        assert all(env[name] == "1" for name in previous.THREADS)
        before, after = row["budget_before"], row["budget_after"]
        family = "markowitz" if model == "M" else "kelly"
        assert before["calls"] - after["calls"] == 1 and before[family] - after[family] == 4
        assert before["retries"] == after["retries"] == 0 and state["remaining"] == after

        if model == "B" and failure == "interruption":
            raise InterruptedError("test process cut")
        output = cwd / ("result" if model == "M" else "evidence")
        output.mkdir()
        payload = previous.payload(model)
        if model == "B" and failure == "missing_evidence":
            del payload["proof.json"]
        for name, raw in payload.items():
            (output / name).write_bytes(raw)
        raw = b"SYNTHETIC substituted table\n" if model == "B" and failure == "targets_disagree" else previous.target(model)
        if failure != "optional_targets_absent":
            (output / "targets.csv").write_bytes(raw)
        (output / "trace.txt").write_bytes(b"synthetic process trace\n")
        exit_code = 7 if model == "B" and failure == "exit_failure" else 0
        return SimpleNamespace(returncode=exit_code, stdout=b"synthetic result", stderr=b"")

    def verify(call, book, proof_work):
        model = call.job["model"]
        trace["verified"].append(model)
        assert call.job == book.receipt["job"] and call.bound is book.bound
        assert book.receipt["scope"] == batch.SYNTHETIC
        assert book.payload == previous.payload(model) and book.process_targets is None
        assert proof_work.parent == work and not proof_work.exists()
        if model == "M" and failure == "last_proof_refused":
            raise ValueError("test_last_proof_refused")
        return previous.target(model)

    def diagnose(call, raw, *, lock_sha256, targets_sha256):
        model = call.job["model"]
        trace["diagnosed"].append(model)
        state = json.loads((work / "journal.json").read_bytes())
        assert list(state["frozen"]) == list(batch.MODELS)
        assert state["frozen"][model] == dict(lock_sha256=lock_sha256, targets_sha256=targets_sha256)
        assert raw == previous.target(model) and targets_sha256 == attempt.digest(raw)
        assert lock_sha256 == call.job["packet_lock_sha256"]
        return dict(model=model, signal=batch.TEST, scope=batch.SYNTHETIC, status="PASS", submission="STOP", rows=[])

    result = once.run_once(calls, None if failure == "environment_missing" else observed, work, verify, diagnose, invoke)
    return result, trace
