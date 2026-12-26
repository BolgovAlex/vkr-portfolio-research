"""Поставщик искусственных папок, результатов процесса и проверок цепочки"""

import json
from pathlib import Path
from types import SimpleNamespace

from research.hq_reviews.r36.results.sol_2 import attempt

from . import process_call, single_pass as batch


THREADS = ("BLIS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")
FAILURES = {
    "interruption": ("STOP", "interrupted", "B"),
    "unprepared_file": ("STOP", "workspace_changed", "B"),
    "exit_failure": ("STOP", "process_exit_nonzero", "B"),
    "runtime_missing": ("UNKNOWN", "runtime_unattested", "B"),
    "incomplete_payload": ("UNKNOWN", "incomplete_payload", "B"),
    "targets_disagree": ("STOP", "process_targets_disagree", "B"),
    "last_proof_refused": ("STOP", "test_last_proof_refused", "M"),
}


def fixture(root):
    root.mkdir(parents=True)
    interpreter = root / "interpreter.fixture"
    interpreter.write_bytes(b"synthetic executable fingerprint\n")
    expected = dict(python="TEST", implementation="TEST", arch="TEST", os="TEST", numpy="TEST", scipy="TEST",
                    binaries={name: attempt.digest(interpreter.read_bytes()) for name in ("python", "numpy", "scipy")})
    environment = attempt.encode(expected)
    result = {}
    for slot_no, model in attempt.ORDER:
        directory = root / model
        (directory / "input").mkdir(parents=True)
        files = {name: f"test {model} {name}\n".encode() for name in
                 ("forecast.json", "holdings.csv", "marks.csv", "state.csv")}
        for name, raw in files.items():
            (directory / "input" / name).write_bytes(raw)
        script = "worker.py" if model == "M" else "code/run.py"
        entry = directory / script
        entry.parent.mkdir(exist_ok=True)
        entry.write_bytes(b"synthetic invocation fixture\n")
        other = ("search", "fixture") if model == "M" else ("input", "evidence")
        packet = SimpleNamespace(model=model, signal=batch.TEST, files=files,
                                 lock=attempt.encode(dict(hashes=batch._hashes(files))))
        bound = SimpleNamespace(packet=packet)
        description = dict(
            command=["python3.13", "-I", "-B", script, *other], packet_lock_sha256=attempt.digest(packet.lock),
            environment=dict(runtime=expected, threads=dict.fromkeys(THREADS, "1")),
            environment_sha256=attempt.digest(environment), authorization=batch.AUTH, executed=False,
            runtime_status="UNKNOWN", input_sha256=batch._hashes(files),
            files_sha256={script: attempt.digest(entry.read_bytes())},
        )
        manifest = attempt.workspace_files(directory)
        slot = dict(slot=slot_no, path="nominal", model=model, signal=batch.TEST, authorization=batch.AUTH)
        job = dict(slot=slot_no, model=model, signal=batch.TEST, packet_lock_sha256=attempt.digest(packet.lock),
                   workspace_sha256=attempt.workspace_hash(manifest),
                   command_sha256=attempt.digest(attempt.encode(description)),
                   snapshot_sha256=attempt.digest(f"test snapshot {model}".encode()))
        result[model] = process_call.PreparedCall(slot, bound, job, directory, description, manifest, environment)
    return result, process_call.Runtime(interpreter, expected)


def payload(model):
    return {name: attempt.encode(dict(model=model, signal=batch.TEST, type=name, scope=batch.SYNTHETIC))
            for name in sorted(batch.PAYLOAD[model])}


def target(model):
    return f"SYNTHETIC {model}\n".encode()


def exercise(work, prepared, runtime, failure=None):
    if failure == "unprepared_file":
        (prepared["B"].directory / "extra.tmp").write_bytes(b"not in workspace receipt\n")
    trace = dict(invoked=[], verified=[], analyzed=[])

    def invoke(argv, *, cwd, executable, env, capture_output, check):
        model = cwd.name
        trace["invoked"].append(model)
        record = json.loads((work / "journal.json").read_bytes())["records"][-1]
        limits = {"H": (2, 4, 4), "B": (1, 0, 4), "M": (0, 0, 0)}
        assert record["phase"] == "RESERVED" and record["job"] == prepared[model].job
        assert tuple(record["remaining"][key] for key in ("calls", "kelly", "markowitz")) == limits[model]
        assert list(argv) == record["command"] == prepared[model].description["command"]
        assert executable == runtime.executable and capture_output and not check
        assert all(env[name] == "1" for name in THREADS)
        if model == "B" and failure == "interruption":
            raise InterruptedError("synthetic interrupt")
        directory = cwd / ("result" if model == "M" else "evidence")
        directory.mkdir()
        files = payload(model)
        if model == "B" and failure == "incomplete_payload":
            del files["proof.json"]
        for name, raw in files.items():
            (directory / name).write_bytes(raw)
        claimed = b"wrong synthetic table" if model == "B" and failure == "targets_disagree" else target(model)
        (directory / "targets.csv").write_bytes(claimed)
        (directory / "trace.txt").write_bytes(b"synthetic process trace\n")
        exit_code = 7 if model == "B" and failure == "exit_failure" else 0
        return SimpleNamespace(returncode=exit_code, stdout=b"synthetic process", stderr=b"")

    def receive(model, log):
        observed = None if model == "B" and failure == "runtime_missing" else runtime
        return process_call.call_once(prepared[model], observed, log, invoke)

    def verify(slot, bound, receipt, data):
        model = slot["model"]
        trace["verified"].append(model)
        assert data == payload(model)
        assert set(receipt["files_sha256"]) == batch.PROOFS[model]
        assert receipt["job"] == prepared[model].job
        meta = dict(model=model, signal=batch.TEST, scope=batch.SYNTHETIC, authorization=batch.AUTH)
        if model == "M" and failure == "last_proof_refused":
            return dict(meta, status="STOP", step="CERTIFICATES", reason="test_last_proof_refused")
        raw = target(model)
        return dict(meta, status="PASS", targets=raw, targets_sha256=attempt.digest(raw),
                    packet_lock_sha256=attempt.digest(bound.packet.lock))

    def analyze(slot, bound, report, *, lock_sha256, targets_sha256):
        model = slot["model"]
        trace["analyzed"].append(model)
        saved = json.loads((work / "journal.json").read_bytes())["frozen"]
        assert list(saved) == list(batch.MODELS)
        assert report["targets"] == target(model)
        assert lock_sha256 == attempt.digest(bound.packet.lock) == saved[model]["lock_sha256"]
        assert targets_sha256 == attempt.digest(report["targets"]) == saved[model]["targets_sha256"]
        return dict(model=model, slot=slot["slot"], signal=batch.TEST, scope=batch.SYNTHETIC, status="PASS",
                    authorization=batch.AUTH, submission="STOP", rows=[],
                    packet_lock_sha256=lock_sha256, targets_sha256=targets_sha256)

    return batch._pass(work, batch.SYNTHETIC, receive, verify, analyze), trace
