"""Два локальных среза одной численной функции и граница общего приема"""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r37.results.astra import inputs, proof_batch as batch
from research.hq_reviews.r37.results.astra.inputs import (
    FEB, HQ, JAN, R36, ROOT, digest, encode, evidence, prior, read, require, source,
)
from research.hq_reviews.r37 import bridge
from research.hq_reviews.r36.results.astra import test_accept as tests
from research.hq_reviews.r34.boundary import prepare
from research.hq_reviews.r29.results.astra import samples

DEC = "2019-12-31"
LOCAL = "LOCAL_TEST_ONLY"


def examples():
    december, january, february = {}, {}, {}
    slots = source.Calendar(ROOT).slots
    jobs = json.loads(read(R36 / "inputs/attempt.json"))["jobs"]
    for i, m in enumerate("HBM"):
        slot = slots[i]
        require((slot["model"], slot["signal"]) == (m, DEC), "initial slot")
        pin = samples.sample(ROOT, slot, archive=True)
        folder = bridge.PILOT / "decisions" / (m+"_"+DEC)
        december[m] = slot, pin, {k:read(folder/k) for k in bridge.FILES[m]}
        january[m] = bridge.archive(m)
        slot, _, pin = prepare(m)
        require(prior._job(slot, pin) == jobs[i], "February job")
        february[m] = slot, pin, jobs[i]
    return december, january, february


def local(work, slot, bound, payload):
    require(slot["signal"] == DEC and slot["slot"] in ("1", "2", "3"), "December only")
    batch.split(slot["model"], payload)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        plan = evidence.coordinator.prepare(ROOT, slot, bound, Path(tmp)/"job", mode="REPLAY")
        require(plan["packet_lock_sha256"] == digest(bound.packet.lock) and plan["searches"] == 0
                and plan["authorization"] == "NOT_GRANTED" and list(plan["cases"]) == evidence.proof.CASES,
                "December packet")
        return batch._calculate(plan, payload)


def blind(work, december, january):
    rows, answers, manifests = [], {}, {}
    for group in (december, january):
        for m,item in group.items():
            slot, bound, *extra = item
            payload = extra[-1]
            with tests.observe() as (calls, manifest):
                if group is december:
                    raw = local(work, *item)
                    scope, receipt_sha = LOCAL, ""
                else:
                    report = batch.verify(ROOT, *item, work)
                    require(report["status"] == "PASS", report.get("reason", "refusal"), report["status"])
                    require(report.keys() == tests.prior.POSITIVE and report["model"] == m
                            and report["scope"] == tests.ARCHIVE and report["authorization"] == "NOT_GRANTED"
                            and report["signal"] == JAN and type(report["targets"]) is bytes
                            and report["targets_sha256"] == digest(report["targets"])
                            and report["packet_lock_sha256"] == digest(bound.packet.lock), "Sol 1 interface")
                    scope, receipt_sha = report["scope"], digest(encode(item[2]))
                    raw = report["targets"]
            require(calls == ["worker.py" if m == "M" else "boundary.py", "calculate.py"], "unexpected sequence")
            require(all(manifest["proofs/"+k] == v for k,v in payload.items())
                    and all(manifest["input/"+k] == v for k,v in bound.packet.files.items()), "process input")
            key = slot["slot"]
            answers[key], manifests[key] = raw, manifest
            lock = json.loads(bound.packet.lock)
            proof_pins = {k:digest(v) for k,v in batch.split(m, payload).items()}
            rows.append(dict(slot=key, model=m, signal=slot["signal"], scope=scope, authorization="NOT_GRANTED",
                             inventory_sha256=bound.inventory_sha256, packet_lock_sha256=digest(bound.packet.lock),
                             **{k.split(".")[0]+"_sha256":v for k,v in sorted(lock["hashes"].items())},
                             order_sha256=digest(encode(lock["ids"])), receipt_sha256=receipt_sha,
                             files_sha256=digest(encode(proof_pins)),
                             report_sha256=digest(payload["candidates.json" if m == "M" else "status.json"]),
                             calculation_sha256=digest(encode({k:digest(v) for k,v in manifest.items()})),
                             targets_sha256=digest(raw), size=len(raw)))
    require(list(answers) == list("123456"), "control order")
    return rows, answers, manifests


def mutations(m, payload):
    # Каждый измененный комплект получает хеши именно передаваемых доказательств
    def changed(name, update):
        doc = json.loads(payload[name])
        update(doc)
        require(doc != json.loads(payload[name]), "unchanged document")
        return dict(payload, **{name:encode(doc)})

    if m == "M":
        for name in ("certificates.json", "candidates.json"):
            prefix = name.split(".")[0].upper()
            yield prefix+"_DATE", changed(name, lambda d:d.update(signal=DEC)), "STOP"
            yield prefix+"_CALLS", changed(name, lambda d:d.update(search_calls=3)), "STOP"
        yield "CASE_CALLS", changed("candidates.json", lambda d:d["cases"]["once/exact"].update(search_calls=0)), "STOP"
        yield "CANDIDATE_MISSING", changed("candidates.json", lambda d:d["cases"].pop("once/exact")), "UNKNOWN"
        yield "PAIR", changed("certificates.json", lambda d:d["cases"]["once/exact"].update(labels={})), "STOP"
        yield "PROCESS_STATUS", changed("candidates.json", lambda d:d.update(status="STOP")), "STOP"
    else:
        yield "REPORT_DATE", changed("status.json", lambda d:d.update(key=[m, DEC])), "STOP"
        yield "REPORT_CALLS", changed("status.json", lambda d:d.update(searches=3)), "STOP"
        yield "REPORT_PROOFS", changed("status.json", lambda d:d.update(proofs=3)), "STOP"
        yield "PROCESS_STATUS", changed("status.json", lambda d:d.update(status="STOP")), "STOP"
        yield "CASE_STATUS", changed("status.json", lambda d:d["representations"][-1].update(status="STOP")), "STOP"
        yield "CASE_KEY", changed("status.json", lambda d:d["representations"][0]["key"].reverse()), "STOP"
        yield "PAIR", changed("proof.json", lambda d:d[-1]["center"].append("0")), "STOP"
    for case in ("PROOF", "INCOMPLETE"):
        yield case, tests.changed(m, payload, case), "UNKNOWN" if case == "INCOMPLETE" else "STOP"


def refusals(work, january, february):
    rows = []

    def reject(test, slot, bound, receipt, payload, step, status="STOP"):
        with tests.observe() as (calls, files):
            report = batch.verify(ROOT, slot, bound, receipt, payload, work)
        require(report.keys() == tests.prior.NEGATIVE and all(type(v) is str and v for v in report.values())
                and report["model"] == slot["model"] and report["signal"] == slot["signal"]
                and report["scope"] == (tests.ARCHIVE if slot["signal"] == JAN else tests.PREP)
                and report["authorization"] == "NOT_GRANTED" and report["status"] == status and report["step"] == step,
                (slot["model"], test, report.get("status"), report.get("step"), report.get("reason")))
        require(bool(files) == (step == "CERTIFICATES") and (slot["signal"] != FEB or not calls), "unexpected call")
        rows.append(dict(slot=slot["slot"], test=test, **report, calculation=bool(files), issued=False,
                         receipt_sha256=digest(encode(receipt)),
                         payload_sha256=digest(encode({k:digest(v) for k,v in payload.items()}))))

    for m,(slot, bound, receipt, payload) in january.items():
        reject("READY_TARGETS", slot, bound, receipt, dict(payload, **{"targets.csv":b"invalid"}), "EVIDENCE")
        reject("NO_FILES", slot, bound, receipt, {}, "EVIDENCE", "UNKNOWN")
        reject("NO_REPORT", slot, bound, receipt, batch.split(m, payload), "EVIDENCE", "UNKNOWN")
        reject("SYNTHETIC", slot, bound, dict(receipt, scope="SYNTHETIC"), payload, "AUTHORIZATION")
        reject("RECEIPT_DATE", slot, bound, dict(receipt, job=dict(receipt["job"], signal=DEC)), payload, "BINDING")
        reject("REPORT_IN_RECEIPT", slot, bound, tests.receipt(receipt["job"], payload), payload, "BINDING")
        reject("OTHER_BOOK", slot, january["H" if m != "H" else "B"][1], receipt, payload, "INPUT")
        run = batch._calculate
        with patch.object(batch, "_calculate", lambda plan,data:run(dict(plan, signal=DEC), data)):
            reject("PROCESS_DATE", slot, bound, receipt, payload, "CERTIFICATES")
        for test, data, status in mutations(m, payload):
            revised = tests.receipt(receipt["job"], batch.split(m, data))
            if test in ("PAIR", "PROOF", "INCOMPLETE"):
                require(revised["files_sha256"] != receipt["files_sha256"], "unchanged evidence hash")
            reject(test, slot, bound, revised, data, "CERTIFICATES", status)

    for m,(slot, bound, job) in february.items():
        reject("MISSING", slot, bound, tests.receipt(job, {}, tests.PREP, "UNKNOWN"), {}, "EVIDENCE", "UNKNOWN")
        # Пустые тестовые документы проверяют допуск до разбора и до запуска процесса
        payload = dict.fromkeys(bridge.FILES[m], b"{}")
        files = batch.split(m, payload)
        for scope in (tests.PREP, "SYNTHETIC", tests.ARCHIVE):
            reject(scope, slot, bound, tests.receipt(job, files, scope), payload, "AUTHORIZATION")
        bad = dict(job, workspace_sha256="0"*64)
        reject("OTHER_JOB", slot, bound, tests.receipt(bad, files, tests.PREP), payload, "BINDING")
    require(len({(r["slot"], r["test"]) for r in rows}) == len(rows), "duplicate refusal")
    return rows


def test_batch():
    inputs.audit()
    december, january, february = examples()
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        rows, _, _ = blind(work, december, january)
        errors = refusals(work, january, february)
        require(not list(work.iterdir()), "unexpected files")
        print("PASS", len(rows), "answers before comparison,", len(errors), "expected refusals")
        print("blind.csv SHA-256", digest(tests.table(rows)))


if __name__ == "__main__":
    test_batch()
