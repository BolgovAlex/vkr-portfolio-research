"""Локальный проход H, B, M для исполнения после отдельного решения штаба"""

from copy import deepcopy
from dataclasses import replace
from itertools import combinations
import json
from pathlib import Path

from research.hq_reviews.r36.results.sol_2 import attempt, simulation as journal_io
from research.hq_reviews.r37.results.sol_2 import process_call, single_pass as batch


MODELS = batch.MODELS
SHORT = Path("research/hq_reviews/r38/inputs/short.json")
SHORT_SHA256 = "0ec68c6deab5f39c409a9be3bcc2d4ab1bbfbac34135f0584684bd6ba62015b6"


class Journal(batch.Journal):
    """Использует атомарную запись R36 и фиксацию таблиц R37"""

    def __init__(self, work, scope, attempt_id, maximum, commitments):
        try:
            work.mkdir(parents=True)
        except FileExistsError as error:
            raise batch.Refusal("repeated_start") from error
        self.path = work / "journal.json"
        self.state = dict(
            scope=scope, attempt_id=attempt_id, authorization=batch.AUTH, submission="STOP", status="UNKNOWN",
            proposed_maximum=dict(maximum), remaining=dict(maximum), commitments=commitments, records=[], frozen={},
        )
        with self.path.open("xb") as file:
            journal_io._flush(file, self.state)

    def reserve(self, job, argv):
        reserved = [row for row in self.state["records"] if row["phase"] == "RESERVED"]
        model = job["model"]
        batch.require(self.state["status"] == "UNKNOWN" and len(reserved) < len(MODELS)
                      and model == MODELS[len(reserved)], "repeated_or_out_of_order_call")
        remaining = self.state["remaining"]
        family = "markowitz" if model == "M" else "kelly"
        batch.require(remaining["calls"] > 0 and remaining[family] >= 4 and remaining["retries"] == 0,
                      "budget_exhausted")
        before = dict(remaining)
        remaining["calls"] -= 1
        remaining[family] -= 4
        self.append("RESERVED", model=model, job=dict(job), command=list(argv), budget_before=before,
                    budget_after=dict(remaining))


def short_plan():
    raw = (attempt.ROOT / SHORT).read_bytes()
    batch.require(attempt.digest(raw) == SHORT_SHA256, "short_plan_hash")
    return json.loads(raw)


def _preflight(calls, observed, work):
    if calls is None or isinstance(calls, dict) and calls.keys() < set(MODELS):
        raise batch.Refusal("missing_calls", "UNKNOWN")
    batch.require(isinstance(calls, dict) and tuple(calls) == MODELS, "call_order")
    if any(call is None for call in calls.values()):
        raise batch.Refusal("missing_call", "UNKNOWN")
    batch.require(all(isinstance(call, process_call.PreparedCall) for call in calls.values()), "prepared_call_type")
    signal = calls["H"].job["signal"]
    batch.require(signal in (attempt.SIGNAL, batch.TEST), "call_signal")
    attempt.validate_jobs([call.job for call in calls.values()], signal)
    if signal == batch.TEST:
        scope, identifier, maximum = batch.SYNTHETIC, "TEST_R38_ONCE", attempt.MAXIMUM
    else:
        scope = attempt.SCOPE
        plan = short_plan()
        identifier, maximum = plan["attempt_id"], plan["proposed_maximum"]
        batch.require(maximum == attempt.MAXIMUM, "short_plan_budget")
        for model, sealed in zip(MODELS, plan["jobs"], strict=True):
            call = calls[model]
            batch.require(call.job == {key: sealed[key] for key in attempt.JOB_KEYS}
                          and call.commitment == sealed["control"], "short_plan_binding")

    directories = [work.resolve(), *(call.directory.resolve() for call in calls.values())]
    batch.require(not any(a.is_relative_to(b) or b.is_relative_to(a) for a, b in combinations(directories, 2)),
                  "workspace_overlap")
    for call in calls.values():
        process_call._verify_prepared(call)
        process_call._runtime(call, observed)
    return scope, identifier, maximum


def _proof_book(call, book, journal):
    """Передать Astra только байты из зарегистрированного выхода вызова"""
    entry = journal.state["records"][-1]
    model = call.job["model"]
    batch.require(entry["phase"] == "RETURNED" and entry["model"] == model and entry["returncode"] == 0
                  and book.slot == call.slot and book.bound is call.bound, "process_binding")
    proof_names = batch.PROOFS[model]
    batch.require(book.payload.keys() == batch.PAYLOAD[model]
                  and all(isinstance(raw, bytes) and raw for raw in book.payload.values()), "process_payload")
    payload_hashes = batch._hashes(book.payload)
    receipt = dict(job=call.job, status="PASS", scope=journal.state["scope"],
                   files_sha256={name: payload_hashes[name] for name in sorted(proof_names)})
    batch.require(book.receipt == receipt, "process_receipt")
    prefix = "result/" if model == "M" else "evidence/"
    files = entry["files_sha256"]
    batch.require(all(files.get(prefix + name) == pin for name, pin in payload_hashes.items()),
                  "process_payload_hash")
    target_hash = None if book.process_targets is None else attempt.digest(book.process_targets)
    batch.require(files.get(prefix + "targets.csv") == target_hash, "process_target_hash")
    return replace(book, process_targets=None)


def _frozen_bytes(work, seals):
    return {model: batch._read_frozen(work / "verified" / f"{model}.csv", seal["targets_sha256"])
            for model, seal in seals.items()}


def _error(error):
    if isinstance(error, (InterruptedError, KeyboardInterrupt)):
        return "STOP", "interrupted"
    if isinstance(error, FileNotFoundError):
        return "UNKNOWN", "required_file_missing"
    status = getattr(error, "status", None)
    if status in ("STOP", "UNKNOWN"):
        return status, str(getattr(error, "reason", str(error)))
    if isinstance(error, ValueError):
        return "STOP", str(error)
    return "STOP", "step_failed"


def run_once(calls, observed, work, verify, diagnose, invoke):
    """Внутренний проход. Системный исполнитель и решение о допуске находятся у штаба"""
    work = Path(work).absolute()
    reports = {model: dict(status="UNKNOWN") for model in MODELS}
    diagnostics = {}
    result = dict(reports=reports, diagnostics=diagnostics)
    if work.exists() or work.is_symlink():
        return dict(result, status="STOP", reason="repeated_start")

    try:
        scope, identifier, maximum = _preflight(calls, observed, work)
        journal = Journal(work, scope, identifier, maximum, {model: calls[model].commitment for model in MODELS})
    except (Exception, KeyboardInterrupt) as error:
        status, reason = _error(error)
        return dict(result, status=status, reason=reason)

    seals = {}
    step, model = "PROCESS", ""
    try:
        for model in MODELS:
            call = calls[model]
            step = "PROCESS"
            book = process_call.call_once(call, observed, journal, invoke)
            step = "BIND_OUTPUT"
            proof = _proof_book(call, book, journal)
            step = "VERIFY"
            checked_call, checked_book = deepcopy((call, proof))
            raw = verify(checked_call, checked_book, work / ("proof_" + model))
            if raw is None or isinstance(raw, bytes) and not raw:
                raise batch.Refusal("missing_verified_targets", "UNKNOWN")
            batch.require(isinstance(raw, bytes), "verified_targets_type")
            step = "COMPARE_TARGETS"
            batch.require(book.process_targets is None or raw == book.process_targets, "process_targets_disagree")
            step = "SAVE_TABLE"
            path = work / "verified" / f"{model}.csv"
            batch._save_targets(path, raw)
            seal = dict(lock_sha256=call.job["packet_lock_sha256"], targets_sha256=attempt.digest(raw))
            seals[model] = seal
            reports[model] = dict(status="PASS", targets_sha256=seal["targets_sha256"])
            journal.append("VERIFIED", model=model, **seal)

        step = "FREEZE"
        _frozen_bytes(work, seals)
        journal.freeze(seals)
        diagnostics.update({model: dict(status="UNKNOWN") for model in MODELS})

        for model, seal in seals.items():
            step = "DIAGNOSE"
            call = calls[model]
            raw = _frozen_bytes(work, seals)[model]
            value = diagnose(deepcopy(call), raw, **seal)
            batch.require(isinstance(value, dict) and (value.get("model"), value.get("signal"), value.get("submission"))
                          == (model, call.job["signal"], "STOP"), "diagnostic_binding")
            if value.get("status") in ("STOP", "UNKNOWN"):
                diagnostics[model] = value
                raise batch.Refusal(str(value.get("reason", "diagnostic_refused")), value["status"])
            batch.require(value.get("status") == "PASS", "diagnostic_status")
            diagnostics[model] = value
            journal.append("DIAGNOSED", model=model)
        step = "FROZEN_RECHECK"
        _frozen_bytes(work, seals)
    except (Exception, KeyboardInterrupt) as error:
        status, reason = _error(error)
        if step == "DIAGNOSE" and diagnostics[model] == {"status": "UNKNOWN"}:
            diagnostics[model] = dict(status=status, reason=reason)
        elif not journal.state["frozen"] and step != "FREEZE":
            reports[model] = dict(status=status)
        journal.finish(status, step, reason, model)
        return dict(result, status=status, reason=reason)
    journal.finish("PASS", "DONE")
    return dict(result, status="PASS", reason="")
