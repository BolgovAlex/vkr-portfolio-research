"""Проверка рабочей папки и транспорт одного вызова, который передает штаб"""

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import platform
import sys

from research.hq_reviews.r36.results.sol_2 import attempt

from . import single_pass as batch


@dataclass(frozen=True)
class Runtime:
    executable: Path
    snapshot: dict


@dataclass(frozen=True)
class PreparedCall:
    slot: dict
    bound: object
    job: dict
    directory: Path
    description: dict
    files: dict
    required_environment: bytes
    commitment: str = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "commitment", self.control_hash())

    def control_hash(self):
        message = dict(slot=self.slot, job=self.job, command=self.description, files=self.files,
                       environment_sha256=attempt.digest(self.required_environment))
        return attempt.digest(attempt.encode(message))


def observe_runtime():
    """Снять отпечатки того же Python и библиотек, что в описи R25"""
    from numpy import __version__ as numpy_version
    from numpy._core import _multiarray_umath
    from scipy import __version__ as scipy_version
    from scipy.optimize import _slsqplib

    # Сохраняем путь внутри venv для дочернего процесса, хеш берется по байтам интерпретатора
    executable = Path(sys.executable).absolute()
    binaries = {"python": executable, "numpy": Path(_multiarray_umath.__file__), "scipy": Path(_slsqplib.__file__)}
    snapshot = dict(python=platform.python_version(), os=platform.mac_ver()[0], arch=platform.machine(),
                    implementation=platform.python_implementation(), numpy=numpy_version, scipy=scipy_version,
                    binaries={name: attempt.digest(path.read_bytes()) for name, path in binaries.items()})
    return Runtime(executable, snapshot)


def bind_prepared(root, workspace, slot, handoff, bound):
    """Связать готовую папку 28.02 с описью штаба. Здесь нет вызова процесса"""
    root = Path(root).resolve()
    batch.check_inputs(root)
    plan = attempt.read_plan(root)
    job = next((item for item in plan["jobs"] if item["slot"] == slot["slot"]), None)
    batch.require(job is not None and (slot["model"], slot["signal"], slot["authorization"])
                  == (job["model"], job["signal"], batch.AUTH)
                  and handoff.previous["snapshot_sha256"] == job["snapshot_sha256"], "prepared_slot_or_snapshot")
    directory = Path(workspace).absolute()
    descriptions = json.loads((root / attempt.COMMANDS).read_bytes())
    files = attempt._prepared_files(attempt._csv(root, attempt.R36 / "inputs/workspaces.csv"), job)
    command = PreparedCall(dict(slot), bound, job, directory, descriptions[job["slot"]], files,
                           (root / attempt.ENVIRONMENT).read_bytes())
    _verify_prepared(command)
    return command


def _verify_prepared(call):
    batch.require(call.control_hash() == call.commitment, "prepared_binding_changed")
    job, slot = call.job, call.slot
    packet = call.bound.packet
    batch.require((slot["slot"], slot["model"], slot["signal"], slot["path"], slot["authorization"])
                  == (job["slot"], job["model"], job["signal"], "nominal", batch.AUTH)
                  and (packet.model, packet.signal) == (job["model"], job["signal"])
                  and attempt.digest(packet.lock) == job["packet_lock_sha256"], "workspace_job")
    batch.require(batch._hashes(packet.files) == call.description["input_sha256"]
                  and json.loads(packet.lock)["hashes"] == call.description["input_sha256"], "workspace_packet")
    attempt.check_command(job, call.description, call.files, call.required_environment)
    output = call.directory / ("result" if job["model"] == "M" else "evidence")
    batch.require(not output.exists() and not output.is_symlink(), "output_already_exists")
    actual = attempt.workspace_files(call.directory)
    batch.require(actual == call.files and attempt.workspace_hash(actual) == job["workspace_sha256"],
                  "workspace_changed")
    return output


def _runtime(call, observed):
    if not isinstance(observed, Runtime):
        raise batch.Refusal("runtime_unattested", "UNKNOWN")
    expected = call.description["environment"]["runtime"]
    if observed.snapshot != expected:
        raise batch.Refusal("runtime_mismatch")
    interpreter = observed.executable
    batch.require(interpreter.is_absolute() and interpreter.is_file()
                  and attempt.digest(interpreter.read_bytes()) == expected["binaries"]["python"],
                  "interpreter_mismatch")
    return interpreter


def _outputs(call, directory, result, log):
    """Снять отпечатки всех выходов и вернуть только однодневный набор доказательств"""
    completed = (type(getattr(result, "returncode", None)) is int
                 and isinstance(getattr(result, "stdout", None), bytes)
                 and isinstance(getattr(result, "stderr", None), bytes))
    model = call.job["model"]
    try:
        actual = attempt.workspace_files(call.directory)
    except (ValueError, OSError):
        log.append("RETURNED", model=model, returncode=result.returncode if completed else "UNKNOWN",
                   output_hashes="UNKNOWN")
        raise batch.Refusal("output_tree_invalid") from None
    changed = {name: pin for name, (_, pin) in actual.items() if actual[name] != call.files.get(name)}
    log.append("RETURNED", model=model, returncode=result.returncode if completed else "UNKNOWN",
               stdout_sha256=attempt.digest(result.stdout) if completed else "UNKNOWN",
               stderr_sha256=attempt.digest(result.stderr) if completed else "UNKNOWN",
               files_sha256=changed)
    batch.require(completed, "process_result_fields")
    batch.require(result.returncode == 0, "process_exit_nonzero")
    batch.require(all(actual.get(key) == value for key, value in call.files.items()), "process_modified_inputs")
    prefix = directory.name + "/"
    batch.require(all(name.startswith(prefix) for name in changed), "output_outside_expected_directory")

    def read(name):
        relative = prefix + name
        if relative not in changed:
            return None
        path = directory / name
        batch.require(not directory.is_symlink() and not path.is_symlink(), "output_changed_after_return")
        raw = path.read_bytes()
        batch.require(attempt.digest(raw) == changed[relative], "output_changed_after_return")
        return raw

    payload = {name: read(name) for name in sorted(batch.PAYLOAD[model])}
    if not all(payload.values()):
        raise batch.Refusal("incomplete_payload", "UNKNOWN")
    receipt = dict(job=dict(call.job), status="PASS", scope=log.state["scope"],
                   files_sha256=batch._hashes({key: payload[key] for key in sorted(batch.PROOFS[model])}))
    return batch.Book(call.slot, call.bound, receipt, payload, read("targets.csv"))


def call_once(call, observed, log, invoke):
    """Один зарезервированный вызов. Исполнителя передает внешняя точка допуска"""
    directory = _verify_prepared(call)
    executable = _runtime(call, observed)
    argv = tuple(call.description["command"])
    settings = os.environ.copy()
    settings.update(call.description["environment"]["threads"])
    log.reserve(call.job, argv)
    result = invoke(argv, cwd=call.directory, executable=executable, env=settings, capture_output=True, check=False)
    return _outputs(call, directory, result, log)
