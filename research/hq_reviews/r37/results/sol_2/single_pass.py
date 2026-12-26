"""Последовательная приемка доказательств и диагностика только после фиксации трех таблиц"""

from contextlib import chdir
from copy import deepcopy
from dataclasses import dataclass
import json
import os
from pathlib import Path

from research.hq_reviews.r36.results.sol_2 import attempt, simulation as journal_io


ROOT = attempt.ROOT
AUTH = attempt.AUTH
MODELS = ("H", "B", "M")
ARCHIVE = "ARCHIVE_TEST_ONLY"
SYNTHETIC = "SYNTHETIC"
JAN = "2020-01-31"
TEST = "TEST"
PROOFS = journal_io.EVIDENCE_FILES
PAYLOAD = {model: names | ({"candidates.json"} if model == "M" else {"status.json"})
           for model, names in PROOFS.items()}
REPORT_KEY = {"status", "model", "signal", "scope", "authorization"}
HERE = Path(__file__).resolve().parent


class Refusal(ValueError):
    def __init__(self, reason, status="STOP"):
        super().__init__(reason)
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


@dataclass(frozen=True)
class Book:
    slot: dict
    bound: object
    receipt: dict
    payload: dict[str, bytes]
    process_targets: bytes | None = None


class Journal:
    """Отдельный журнал контроля. Повторный старт отвергается при создании файла"""

    def __init__(self, work, scope):
        require(scope in (ARCHIVE, SYNTHETIC), "journal_scope_not_admitted")
        self.path = work / "journal.json"
        self.state = dict(scope=scope, authorization=AUTH, submission="STOP", status="UNKNOWN",
                          records=[], frozen={})
        if scope == SYNTHETIC:
            self.state["remaining"] = dict(attempt.MAXIMUM)
        require(not work.is_symlink(), "work_symlink")
        work.mkdir(parents=True, exist_ok=True)
        try:
            with self.path.open("xb") as file:
                journal_io._flush(file, self.state)
        except FileExistsError as error:
            raise Refusal("repeated_start") from error

    def append(self, phase, **fields):
        self.state["records"].append(dict(phase=phase, **fields))
        journal_io._save(self.path, self.state)

    def reserve(self, job, argv):
        require(self.state["scope"] == SYNTHETIC and job["signal"] == TEST, "process_budget_not_granted")
        reservations = [row for row in self.state["records"] if row["phase"] == "RESERVED"]
        require(self.state["status"] == "UNKNOWN" and len(reservations) < len(MODELS)
                and job["model"] == MODELS[len(reservations)], "repeated_or_out_of_order_call")
        remaining = self.state["remaining"]
        family = "markowitz" if job["model"] == "M" else "kelly"
        require(remaining["calls"] > 0 and remaining[family] >= 4, "budget_exhausted")
        remaining["calls"] -= 1
        remaining[family] -= 4
        self.append("RESERVED", model=job["model"], job=dict(job), command=list(argv), remaining=dict(remaining))

    def freeze(self, table_hashes):
        self.state["frozen"] = table_hashes
        self.append("FROZEN")

    def finish(self, status, step, reason="", model=""):
        self.state.update(status=status, step=step, reason=reason)
        self.append("FINISH", status=status, step=step, reason=reason, model=model)


def pins():
    return json.loads((HERE / "input_pins.json").read_bytes())


def check_inputs(root):
    require(root == ROOT, "root_outside_loaded_checkout")
    for rel, expected in pins()["files"].items():
        path = root / rel
        if not path.is_file():
            raise Refusal(f"missing_input: {rel}", "UNKNOWN")
        require(not path.is_symlink() and attempt.digest(path.read_bytes()) == expected, f"input_hash: {rel}")


def prepare(root, work):
    """Сверить подготовку 28.02. Здесь нет исполнителя команды"""
    return attempt.check(root, work)


def _unknown(model, scope):
    return dict(model=model, signal=JAN if scope == ARCHIVE else TEST, scope=scope, authorization=AUTH,
                status="UNKNOWN", step="WAITING", reason="not_reached")


def _hashes(files):
    return {name: attempt.digest(raw) for name, raw in files.items()}


def _book_meta(book, model, scope):
    slot, packet = book.slot, book.bound.packet
    signal = JAN if scope == ARCHIVE else TEST
    number = str((4 if scope == ARCHIVE else 7) + MODELS.index(model))
    require((slot["model"], slot["signal"], slot["slot"], slot["path"], slot["authorization"])
            == (model, signal, number, "nominal", AUTH), "slot_binding")
    require((packet.model, packet.signal) == (model, signal) and isinstance(packet.lock, bytes), "packet_binding")
    lock = attempt.digest(packet.lock)
    require(json.loads(packet.lock)["hashes"] == _hashes(packet.files), "packet_files")
    payload = book.payload
    require(isinstance(payload, dict) and payload.keys() <= PAYLOAD[model]
            and all(isinstance(raw, bytes) for raw in payload.values()), "payload_fields")
    if payload.keys() != PAYLOAD[model] or not all(payload.values()) or book.receipt is None:
        raise Refusal("incomplete_payload", "UNKNOWN")
    receipt = book.receipt
    require(isinstance(receipt, dict) and receipt.keys() == {"job", "scope", "status", "files_sha256"},
            "receipt_fields")
    job = receipt["job"]
    core = dict(model=model, signal=signal, slot=number, packet_lock_sha256=lock)
    require(isinstance(job, dict) and all(job.get(key) == value for key, value in core.items())
            and set(job) == (set(core) if scope == ARCHIVE else attempt.JOB_KEYS), "receipt_job")
    require((receipt["scope"], receipt["status"]) == (scope, "PASS")
            and receipt["files_sha256"] == _hashes({key: payload[key] for key in PROOFS[model]}),
            "receipt_payload_binding")
    return lock


def _check_report(value, model, signal, scope, lock):
    require(isinstance(value, dict) and (value.get("model"), value.get("signal"), value.get("scope"),
                                        value.get("authorization")) == (model, signal, scope, AUTH),
            "report_binding")
    status = value.get("status")
    if status in ("STOP", "UNKNOWN"):
        require(value.keys() == REPORT_KEY | {"step", "reason"}
                and all(isinstance(value[k], str) and value[k] for k in ("step", "reason")), "report_refusal_fields")
        return value
    require(status == "PASS" and value.keys() == REPORT_KEY | {"targets", "targets_sha256", "packet_lock_sha256"},
            "report_fields")
    raw = value["targets"]
    require(isinstance(raw, bytes) and raw and attempt.digest(raw) == value["targets_sha256"]
            and value["packet_lock_sha256"] == lock, "report_hashes")
    return value


def _check_diagnostic(value, model, slot, scope, seal):
    require(isinstance(value, dict) and (value.get("model"), value.get("slot"), value.get("signal"),
                                         value.get("scope"), value.get("authorization"), value.get("submission"))
            == (model, slot["slot"], slot["signal"], scope, AUTH, "STOP"), "diagnostic_binding")
    status = value.get("status")
    require(status in ("PASS", "STOP", "UNKNOWN"), "diagnostic_status")
    if status == "PASS":
        require(value.get("packet_lock_sha256") == seal["lock_sha256"]
                and value.get("targets_sha256") == seal["targets_sha256"] and isinstance(value.get("rows"), list),
                "diagnostic_hashes")
    return value


def _save_targets(path, raw):
    path.parent.mkdir(exist_ok=True)
    with path.open("xb") as file:
        file.write(raw)
        file.flush()
        os.fsync(file.fileno())


def _read_frozen(path, expected):
    require(not path.is_symlink(), "verified_table_symlink")
    raw = path.read_bytes()
    require(attempt.digest(raw) == expected, "verified_table_changed")
    return raw


def _status(error):
    if isinstance(error, FileNotFoundError):
        return "UNKNOWN", "required_file_missing"
    if isinstance(error, (InterruptedError, KeyboardInterrupt)):
        return "STOP", "interrupted"
    if isinstance(error, (Refusal, attempt.Refusal)):
        return error.status, str(error)
    status = getattr(error, "status", None)
    if status in ("STOP", "UNKNOWN"):
        return status, str(getattr(error, "reason", "callback_or_source_failed"))
    return "STOP", "callback_or_source_failed"


def _pass(work, scope, receive, verify, analyze):
    """Архив и тест транспорта используют один порядок и одну фиксацию"""
    require(scope in (ARCHIVE, SYNTHETIC), "scope_not_admitted")
    work = Path(work).absolute()
    reports = {model: _unknown(model, scope) for model in MODELS}
    diagnostics = {}
    meta = dict(scope=scope, authorization=AUTH, submission="STOP", reports=reports, diagnostics=diagnostics)
    try:
        log = Journal(work, scope)
    except (Refusal, OSError) as error:
        status, reason = _status(error)
        return dict(meta, status=status, step="JOURNAL", reason=reason)

    books, table_hashes = {}, {}
    model, step = "", "INPUT"
    try:
        for model in MODELS:
            step = "INPUT"
            book = receive(model, log)
            lock = _book_meta(book, model, scope)
            slot = book.slot
            log.append("RECEIVED", model=model, slot=slot["slot"], packet_lock_sha256=lock,
                       payload_sha256=_hashes(book.payload), receipt=book.receipt)

            step = "VERIFY"
            report = verify(dict(slot), deepcopy(book.bound), deepcopy(book.receipt), dict(book.payload))
            value = _check_report(report, model, slot["signal"], scope, lock)
            if value["status"] != "PASS":
                reports[model] = dict(value)
                raise Refusal(value["reason"], value["status"])
            if book.process_targets is not None:
                step = "PROCESS_TARGETS"
                require(book.process_targets == report["targets"], "process_targets_disagree")
            step = "SAVE_TABLE"
            path = work / "verified" / f"{model}.csv"
            _save_targets(path, report["targets"])
            books[model] = book
            table_hashes[model] = dict(lock_sha256=lock, targets_sha256=report["targets_sha256"])
            reports[model] = dict(report)
            log.append("VERIFIED", model=model)

        step = "FREEZE"
        for model, seal in table_hashes.items():
            _read_frozen(work / "verified" / f"{model}.csv", seal["targets_sha256"])
        log.freeze(table_hashes)
        diagnostics.update({model: _unknown(model, scope) for model in MODELS})

        for model, book in books.items():
            step = "ANALYZE"
            seal = table_hashes[model]
            raw = _read_frozen(work / "verified" / f"{model}.csv", seal["targets_sha256"])
            report = reports[model] | {"targets": raw}
            value = analyze(dict(book.slot), deepcopy(book.bound), report, **seal)
            value = _check_diagnostic(value, model, book.slot, scope, seal)
            if value["status"] != "PASS":
                diagnostics[model] = value
                raise Refusal(str(value.get("reason", "diagnostic_refused")), value["status"])
            diagnostics[model] = value
            log.append("ANALYZED", model=model)
    except (Exception, KeyboardInterrupt) as error:
        status, reason = _status(error)
        if step == "ANALYZE" and diagnostics[model].get("reason") == "not_reached":
            diagnostics[model] = _unknown(model, scope) | dict(status=status, step=step, reason=reason)
        elif step not in ("FREEZE", "ANALYZE") and reports[model].get("reason") == "not_reached":
            reports[model] = _unknown(model, scope) | dict(status=status, step=step, reason=reason)
        log.finish(status, step, reason, model)
        return dict(meta, status=status, step=step, reason=reason)
    log.finish("PASS", "DONE")
    return dict(meta, status="PASS", step="DONE", reason="")


def replay(root, work, verify, analyze):
    """Принять январские входы штаба и передать расчеты по H, B, M"""
    root = Path(root).resolve()
    work = Path(work).absolute()
    try:
        check_inputs(root)
        from research.hq_reviews.r37.bridge import archive
    except (Refusal, OSError) as error:
        status, reason = _status(error)
        return dict(status=status, step="INPUT", reason=reason, scope=ARCHIVE, authorization=AUTH, submission="STOP",
                    reports={model: _unknown(model, ARCHIVE) for model in MODELS}, diagnostics={})

    def receive(model, _):
        return Book(*archive(model))

    with chdir(root):
        return _pass(work, ARCHIVE, receive, verify, analyze)
