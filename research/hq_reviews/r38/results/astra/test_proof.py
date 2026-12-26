"""Авторские проверки содержания, отдельно от происхождения процесса"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r38.results.astra import fee, inputs, proof, test_fee
from research.hq_reviews.r38.results.astra.inputs import ROOT, batch, digest, process, require
from research.hq_reviews.r37 import bridge
from research.hq_reviews.r36.results.astra import test_accept as controls

Book = process.batch.Book


def refusal(rows, model, date, case, action, expected="STOP"):
    try:
        action()
    except ValueError as exc:
        status = getattr(exc, "status", "STOP")
        reason = getattr(exc, "reason", str(exc))
        require(status == expected and reason, (case, expected, status, reason))
        rows.append(dict(model=model, signal=date, test=case, status=status, reason=reason, issued=False))
    else:
        raise AssertionError("accepted "+case)


def january(work, failures):
    records, answers = [], {}
    for model in "HBM":
        slot, bound, receipt, payload = bridge.archive(model)
        job = batch.prior._job(slot, bound)
        book = Book(slot, bound, receipt, payload)
        with controls.observe() as (calls, _):
            files = proof.contents(job, slot, bound, book)
            plan = batch.prior._prepare(slot, bound, job, work/model)
            raw = proof.calculate(plan, slot, bound, files)
        require(calls == ["worker.py" if model == "M" else "boundary.py", "calculate.py"], "archive sequence")
        counts = batch.evidence.counts(slot, bound, raw)
        answers[model] = raw
        records.append(dict(model=model, signal=slot["signal"], slot=slot["slot"], scope=receipt["scope"],
                            packet_lock_sha256=job["packet_lock_sha256"], receipt_sha256=digest(inputs.encode(receipt)),
                            targets_sha256=digest(raw), **counts))
        def reject(label, bad, expected="STOP"):
            refusal(failures, model, slot["signal"], label,
                    lambda: proof.contents(job, slot, bound, bad), expected)
        reject("EXTRA_TARGET", replace(book, payload=dict(payload, **{"targets.csv":b"invalid"})))
        reject("MISSING_REPORT", replace(book, payload=batch.split(model,payload)), "UNKNOWN")
        reject("HASHES", replace(book, receipt=dict(receipt, files_sha256={})))
        reject("WRONG_DATE", replace(book, receipt=dict(receipt, job=dict(job,signal="invalid"))))
        reject("NONPASS", replace(book, receipt=dict(receipt, status="STOP")))
        reject("UNKNOWN", replace(book, receipt=dict(receipt, status="UNKNOWN")), "UNKNOWN")
        reject("OTHER_SLOT", replace(book, slot=dict(slot, path="zero")))
        reject("OTHER_ACCOUNT", replace(book, bound=replace(bound, inventory_sha256="0"*64)))
        changed = controls.changed(model, payload, "PROOF")
        revised = controls.receipt(job, batch.split(model, changed))
        require(revised["files_sha256"] != receipt["files_sha256"], "unchanged hash")
        with controls.observe():
            data = proof.contents(job, slot, bound, Book(slot,bound,revised,changed))
            fresh = batch.prior._prepare(slot, bound, job, work/(model+"_bad"))
            refusal(failures, model, slot["signal"], "REHASHED_PROOF",
                    lambda: proof.calculate(fresh, slot, bound, data))
    return records, answers


def prepare(calls, work, failures):
    clean, rows = {}, []
    for model,call in calls.items():
        ref = proof.binding(call)
        empty = Book(call.slot, call.bound, None, {})
        with patch.object(proof, "calculate", side_effect=AssertionError("February calculation")):
            refusal(failures, model, ref["signal"], "MISSING_EVIDENCE",
                    lambda: proof.derive(call, empty, work/(model+"_missing")), "UNKNOWN")
            require(not (work/(model+"_missing")).exists(), "unexpected materialization")
            plan = proof.clean(call, ref, work/model)
            clean[model] = Path(plan["cwd"])
            refusal(failures, model, ref["signal"], "EXISTING_PATH", lambda: proof.clean(call, ref, work/model))
            refusal(failures, model, ref["signal"], "CALL_DIRECTORY",
                    lambda: proof.clean(call, ref, call.directory/"bad"))
            packet = call.bound.packet
            matrices = dict(packet.matrices, once=packet.matrices["once"]+b" ")
            altered = replace(call.bound, packet=replace(packet, matrices=matrices))
            for case,bad in (
                ("WRONG_MATRIX", replace(call, bound=altered)),
                ("CHANGED_SNAPSHOT", replace(call, job=dict(call.job, snapshot_sha256="0"*64))),
                ("CHANGED_WORKSPACE", replace(call, job=dict(call.job, workspace_sha256="0"*64))),
                ("CHANGED_COMMAND", replace(call, description=dict(call.description, executed=True))),
                ("CHANGED_INVENTORY", replace(call, files=dict(list(call.files.items())[1:]))),
                ("CHANGED_ENVIRONMENT", replace(call, required_environment=call.required_environment+b" ")),
            ):
                refusal(failures, model, ref["signal"], case, lambda: proof.binding(bad))
        rows.append(dict(**call.job, control=call.commitment, files=len(call.files), positions=plan["positions"],
                         representations=len(plan["cases"]), input_status="PASS", proof_status="UNKNOWN",
                         authorization=plan["authorization"], submission="STOP", searches=plan["searches"], issued=False))
    return rows, clean


def test_proof():
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        calls = inputs.checked(work/"prepared")
        failures = []
        rows, folders = prepare(calls, work/"verification", failures)
        records, _ = january(work, failures)
        test_fee.boundaries()
        for model in "HB":
            test_fee.compare(calls[model], folders[model], *fee.analyze(calls[model]))
        print("PASS", len(rows), "clean bindings,", len(failures), "refusals, 480 multipliers")
        print("archive.csv SHA-256", digest(controls.table(records)))


if __name__ == "__main__":
    test_proof()
