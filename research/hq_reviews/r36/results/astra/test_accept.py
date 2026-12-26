"""Авторские проверки без открытия эталонной таблицы и без сравнения с ее хешем"""
from contextlib import contextmanager
from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r36.results.astra import accept, inputs
from research.hq_reviews.r36.results.astra.inputs import (
    FEB, JAN, ROOT, R36, digest, encode, evidence, require, source,
)
from research.hq_reviews.r35.results.astra import test_evidence as prior

ARCHIVE = "ARCHIVE_TEST_ONLY"
PREP = "PREPARATION_ONLY"


def table(rows):
    return evidence.coordinator.intake.table(rows, list(rows[0]))


def receipt(job, files, scope=ARCHIVE, status="PASS"):
    return dict(job=job, scope=scope, status=status, files_sha256={k:digest(v) for k,v in files.items()})


def january_job(slot, bound):
    return dict(slot=slot["slot"], model=slot["model"], signal=slot["signal"],
                packet_lock_sha256=digest(bound.packet.lock))


@contextmanager
def observe():
    # Проверяем пути родительского процесса и содержимое папки на входе в расчет
    opened, popen = Path.open, subprocess.Popen
    calls, payload = [], {}

    def guarded(path, *args, **kwargs):
        if "/pilot/nominal/decisions/" in str(path) or path.name in ("targets.csv", "steps.csv", "certificates.csv"):
            raise AssertionError("archived control during accept")
        return opened(path, *args, **kwargs)

    def verify(cmd, *args, **kwargs):
        script = Path(cmd[4]).name
        require(tuple(cmd[:4]) == (sys.executable, "-I", "-S", "-B")
                and ((script, cmd[5]) in (("boundary.py", "inspect"), ("worker.py", "check"))
                     or script == "calculate.py"), "unexpected command")
        calls.append(script)
        if script == "calculate.py":
            folder = Path(kwargs["cwd"])
            for p in folder.rglob("*"):
                require(not p.is_symlink(), "calculation symlink")
                if p.is_file():
                    payload[p.relative_to(folder).as_posix()] = p.read_bytes()
        return popen(cmd, *args, **kwargs)

    # Исключаем доступ к эталонным записям через верхнюю опись R35
    pins = source.SPEC["sha256"]
    filtered = {k:v for k,v in pins.items() if not k.endswith(("/targets.csv", "/steps.csv"))}
    with patch.dict(source.SPEC, {"sha256":filtered}), patch.object(Path, "open", guarded), \
         patch("subprocess.Popen", verify):
        yield calls, payload


def blind(work, january):
    answers, manifests, rows = {}, {}, []
    for m,(slot, bound, files) in january.items():
        job = january_job(slot, bound)
        ticket = receipt(job, files)
        with observe() as (calls, payload):
            result = accept.accept(ROOT, slot, bound, ticket, files, work)
        require(result["status"] == "PASS", result.get("reason", "January refusal"), result["status"])
        require(calls == ["worker.py" if m == "M" else "boundary.py", "calculate.py"], "calculation sequence")
        require(result.keys() == prior.POSITIVE and type(result["targets"]) is bytes
                and all(type(result[k]) is str for k in prior.POSITIVE-{"targets"})
                and result["scope"] == ARCHIVE and result["authorization"] == "NOT_GRANTED"
                and result["model"] == m and result["signal"] == JAN
                and result["packet_lock_sha256"] == job["packet_lock_sha256"]
                and digest(result["targets"]) == result["targets_sha256"], "Sol 1 positive format")
        require(all(payload["proofs/"+k] == v for k,v in files.items())
                and all(payload["input/"+k] == v for k,v in bound.packet.files.items()), "calculation inputs")
        hashes = {k:digest(v) for k,v in payload.items()}
        answers[m], manifests[m] = result, payload
        rows.append(dict(**job, receipt_sha256=digest(encode(ticket)),
                         files_sha256=digest(encode(ticket["files_sha256"])),
                         calculation_sha256=digest(encode(hashes)), calculation_files=len(payload),
                         targets_sha256=result["targets_sha256"], size=len(result["targets"]),
                         scope=result["scope"], authorization=result["authorization"]))
    require(list(answers) == list("HBM"), "control order")
    return rows, answers, manifests


def changed(model, files, case):
    name = "certificates.json" if model == "M" else "proof.json"
    doc = json.loads(files[name])
    if model == "M":
        cases = doc["cases"]
        last = "once/binary64"
        if case == "PROOF":
            proof = cases[last]["proof"]
            proof["turnover"] = str(Fraction(proof["turnover"])+1)
        elif case == "REPRESENTATION":
            cases[last] = cases["separate/exact"]
        else:
            del cases[last]
    elif case == "PROOF":
        doc[-1]["c"][0] = str(Fraction(doc[-1]["c"][0])+1)
    elif case == "REPRESENTATION":
        doc[-1] = doc[0]
    else:
        doc.pop()
    return dict(files, **{name:encode(doc)})


def refusals(work, january, february):
    results = []

    def reject(label, slot, bound, ticket, files, step, status="STOP"):
        with observe() as (calls, payload):
            answer = accept.accept(ROOT, slot, bound, ticket, files, work)
        scope = ARCHIVE if slot["signal"] == JAN else PREP
        require(answer.keys() == prior.NEGATIVE and all(type(v) is str and v for v in answer.values())
                and answer["status"] == status and answer["step"] == step
                and answer["authorization"] == "NOT_GRANTED" and answer["scope"] == scope
                and answer["model"] == slot["model"] and answer["signal"] == slot["signal"],
                (slot["model"], label, step, answer.get("step"), answer.get("reason")))
        require(bool(payload) == (step == "CERTIFICATES") and (scope != PREP or not calls), "unexpected calculation")
        results.append(dict(slot=slot["slot"], test=label, **answer, receipt_sha256=digest(encode(ticket)),
                            calculation=bool(payload), issued=False))

    for m,(slot, bound, files) in january.items():
        job = january_job(slot, bound)
        ticket = receipt(job, files)
        for key in job:
            wrong = dict(job, **{key:"0"*64 if key.endswith("sha256") else "foreign"})
            reject("JOB_"+key.upper(), slot, bound, receipt(wrong, files), files, "BINDING")
        reject("EXTRA_RECORD", slot, bound, dict(ticket, record="fake"), files, "BINDING")
        reject("MISSING_RECEIPT", slot, bound, None, files, "BINDING", "UNKNOWN")
        reject("SYNTHETIC", slot, bound, dict(ticket, scope="SYNTHETIC"), files, "AUTHORIZATION")
        reject("STATUS", slot, bound, dict(ticket, status="STOP"), files, "AUTHORIZATION")
        reject("HASH", slot, bound, dict(ticket, files_sha256={}), files, "BINDING")
        reject("TARGETS", slot, bound, ticket, dict(files, **{"targets.csv":b"fake"}), "EVIDENCE")
        reject("NONE", slot, bound, ticket, {}, "EVIDENCE", "UNKNOWN")
        other = january["B" if m == "H" else "H"]
        reject("OTHER_BOOK", slot, other[1], ticket, files, "INPUT")
        reject("OTHER_PATH", dict(slot, path="zero"), bound, ticket, files, "SLOT")
        packet = bound.packet
        for key in ("state.csv", "forecast.json"):
            altered = dict(packet.files, **{key:packet.files[key]+b" "})
            bad = replace(bound, packet=replace(packet, files=altered))
            reject("CHANGE_"+key.split(".")[0].upper(), slot, bad, ticket, files, "INPUT")
        lock = json.loads(packet.lock)
        lock["ids"].reverse()
        bad = replace(bound, packet=replace(packet, lock=encode(lock)))
        reject("REORDER", slot, bad, receipt(january_job(slot, bad), files), files, "INPUT")
        for test in ("PROOF", "REPRESENTATION", "INCOMPLETE"):
            bad_files = changed(m, files, test)
            new = receipt(job, bad_files)
            require(new["files_sha256"] != ticket["files_sha256"], "unchanged mutation")
            reject(test+"_REHASHED", slot, bound, new, bad_files, "CERTIFICATES",
                   "UNKNOWN" if test == "INCOMPLETE" else "STOP")

    attempt = json.loads(inputs.read(R36 / "inputs/attempt.json"))
    cases = inputs.rows(R36 / "inputs/february.csv")
    require([(r["model"], r["input_case"]) for r in cases]
            == [(m,t) for m in "HBM" for t in ("MISSING", "JANUARY")], "HQ cases")
    for job,(m,(slot, bound)) in zip(attempt["jobs"], february.items(), strict=True):
        require(slot["model"] == job["model"] == m and slot["signal"] == FEB, "February key")
        for row in (r for r in cases if r["model"] == m):
            test = row["input_case"]
            require(row["signal"] == FEB and row["authorization"] == "NOT_GRANTED"
                    and row["submission"] == "STOP", "case scope")
            files = {} if test == "MISSING" else january[m][2]
            ticket = receipt(job, files, PREP, "UNKNOWN" if test == "MISSING" else "PASS")
            reject(test, slot, bound, ticket, files, row["step"], row["evidence"])
        files = prior.headers(m, bound)
        reject("SYNTHETIC", slot, bound, receipt(job, files, "SYNTHETIC"), files, "AUTHORIZATION")
        reject("PREPARED", slot, bound, receipt(job, files, PREP), files, "AUTHORIZATION")
        reject("FALSE_SCOPE", slot, bound, receipt(job, files), files, "AUTHORIZATION")
        for key in ("command_sha256", "snapshot_sha256", "workspace_sha256"):
            wrong = dict(job, **{key:"0"*64})
            reject("JOB_"+key.upper(), slot, bound, receipt(wrong, files, PREP), files, "BINDING")
    require(len({(r["slot"], r["test"]) for r in results}) == len(results), "duplicate refusal")
    return results


def test_accept():
    inputs.audit()
    january, february = prior.examples(ROOT)
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        rows, _, _ = blind(work, january)
        errors = refusals(work, january, february)
        require(not list(work.iterdir()), "unexpected files")
        print("PASS", len(rows), "blind answers,", len(errors), "expected refusals")
        print("blind.csv SHA-256", digest(table(rows)))


if __name__ == "__main__":
    test_accept()
