"""Авторские проверки общего формата Astra и Sol 1 на двух разрешенных срезах"""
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
from research.hq_reviews.r35.results.astra import evidence, source
from research.hq_reviews.r35.results.astra.source import JAN, FEB, ROOT, digest, read, require, rows
from research.hq_reviews.r31.results.astra import fixtures
from research.hq_reviews.r30.results.astra.contract import encode
from research.hq_reviews.r34.boundary import prepare

POSITIVE = {"status", "targets", "model", "signal", "packet_lock_sha256", "targets_sha256", "scope", "authorization"}
NEGATIVE = {"status", "model", "signal", "scope", "authorization", "step", "reason"}


@contextmanager
def isolated():
    opened, popen = Path.open, subprocess.Popen
    calls = []

    def guarded(path, *args, **kwargs):
        if "/pilot/nominal/" in str(path) or path.name in ("targets.csv", "steps.csv", "march.csv"):
            raise AssertionError("archived answer or future slice in check")
        return opened(path, *args, **kwargs)

    def verify(cmd, *args, **kwargs):
        script = Path(cmd[4]).name
        allowed = ((script, cmd[5]) in (("boundary.py", "inspect"), ("worker.py", "check"))
                   or script in ("check_math.py", "emit.py"))
        if tuple(cmd[:4]) != (sys.executable, "-I", "-S", "-B") or not allowed:
            raise AssertionError("unexpected process")
        calls.append(script)
        return popen(cmd, *args, **kwargs)

    with patch.object(Path, "open", guarded), patch("subprocess.Popen", verify):
        yield calls


def examples(root):
    slots = source.Calendar(root).slots
    january, february = {}, {}
    for i, model in enumerate("HBM", 3):
        slot = slots[i]
        require(slot["model"] == model and slot["signal"] == JAN, "January fixture")
        january[model] = (slot, fixtures.samples.packet(root, slot, "OWN"), fixtures.recorded(root, slot))
        slot, handoff, bound = prepare(model)
        require(slot["signal"] == FEB and bound.inventory == handoff.inventory, "February fixture")
        february[model] = slot, bound
    return january, february


def positive(root, work, item):
    slot, bound, files = item
    m = slot["model"]
    with isolated() as calls:
        answer = evidence.check(root, slot, bound, files, work)
    require(answer["status"] == "PASS", answer.get("reason", "January refusal"), answer["status"])
    require(calls == ["worker.py" if m == "M" else "boundary.py", "check_math.py", "emit.py"], "worker sequence")
    require(answer.keys() == POSITIVE and type(answer["targets"]) is bytes
            and all(type(answer[k]) is str for k in POSITIVE-{"targets"})
            and (answer["model"], answer["signal"]) == (m, JAN) and answer["scope"] == "ARCHIVE_TEST_ONLY"
            and answer["authorization"] == "NOT_GRANTED", "positive contract")
    # Только после ответа берем контрольные байты и внешние хеши
    archive = evidence.coordinator.ARCHIVE / "decisions" / (m+"_"+JAN)
    reference = read(root, archive/"targets.csv")
    control = source.unique(rows(root, source.JANUARY), m, JAN)
    lock = digest(bound.packet.lock)
    raw = answer["targets"]
    require(raw == reference and digest(raw) == answer["targets_sha256"] == control["targets_sha256"]
            and lock == answer["packet_lock_sha256"] == control["packet_lock_sha256"]
            and bound.inventory_sha256 == control["ledger_sha256"], "external target or packet control")
    checked = evidence.counts(slot, bound, raw)
    require(all(v == int(control[k]) for k,v in checked.items()), "January counts")
    file_hashes = {k:digest(v) for k,v in files.items()}
    for name,pin in file_hashes.items():
        require(pin == source.SPEC["sha256"][str(archive/name)], "fixture SHA-256")
    bundle = digest(encode(file_hashes))
    require(bundle == control["evidence_sha256"], "R32 evidence binding")
    packet = bound.packet
    matrices = json.loads(packet.lock)["matrices"]
    return dict(slot=slot["slot"], path=slot["path"], model=m, signal=JAN, scope=answer["scope"],
                status=answer["status"], authorization=answer["authorization"], certificates=4, **checked,
                table_control="BYTE_MATCH", inventory_sha256=bound.inventory_sha256, packet_lock_sha256=lock,
                **{k.split(".")[0]+"_sha256":digest(packet.files[k]) for k in sorted(packet.files)},
                **{k+"_sha256":v["matrix_sha256"] for k,v in sorted(matrices.items())},
                candidate_sha256=file_hashes.get("candidate.json", ""), proof_sha256=file_hashes.get("proof.json", ""),
                certificates_sha256=file_hashes.get("certificates.json", ""), evidence_sha256=bundle,
                targets_sha256=digest(raw), provenance_status="UNKNOWN", submission="STOP", searches=0)


def headers(model, bound, foreign=False):
    # Изолированные заголовки без численного решения или архивных доказательств
    matrices = json.loads(bound.packet.lock)["matrices"]
    records = {}
    for case in evidence.proof.CASES:
        mode, current = case.split("/")
        sha = "0"*64 if foreign else matrices[mode]["matrix_sha256"]
        records[case] = dict(interp=mode, current=current, matrix_sha256=sha)
    if model == "M":
        return {"certificates.json":encode(dict(model=model, signal=JAN if foreign else FEB, cases=records))}
    return dict.fromkeys(("candidate.json", "proof.json"), encode(list(records.values())))


def refusals(root, work, january, february):
    results = []

    def reject(label, slot, bound, files, step, status="STOP"):
        with isolated() as calls:
            answer = evidence.check(root, slot, bound, files, work)
        scope = "ARCHIVE_TEST_ONLY" if slot["signal"] == JAN else "PREPARATION_ONLY"
        require(answer.keys() == NEGATIVE and answer["authorization"] == "NOT_GRANTED"
                and answer["model"] == slot["model"] and answer["signal"] == slot["signal"]
                and answer["scope"] == scope and answer["status"] == status and answer["step"] == step
                and all(type(v) is str and v for v in answer.values()), (label, answer.get("reason"), step))
        require("emit.py" not in calls and (scope != "PREPARATION_ONLY" or not calls),
                "forbidden quantity or February process")
        results.append(dict(slot=slot["slot"], path=slot["path"], test=label, **answer, searches=0))

    for m,(slot, bound) in february.items():
        full = headers(m, bound)
        reject("NO_PROOF", slot, bound, {}, "EVIDENCE", "UNKNOWN")
        reject("FOREIGN", slot, bound, headers(m, bound, True), "BINDING")
        reject("TARGETS", slot, bound, dict(full, **{"targets.csv":b"not evidence"}), "EVIDENCE")
        reject("COMPLETE_NAMES", slot, bound, full, "AUTHORIZATION")
        reject("OTHER_BOOK", slot, february["B" if m != "B" else "H"][1], full, "INPUT")
        reject("WRONG_PIN", slot, replace(bound, inventory_sha256="f"*64), full, "INPUT")
        reject("NON_BYTES", slot, bound, dict.fromkeys(full, "text"), "EVIDENCE")
    for m,(slot, bound, files) in january.items():
        reject("NO_PROOF", slot, bound, None, "EVIDENCE", "UNKNOWN")
        reject("TARGETS", slot, bound, dict(files, **{"targets.csv":b""}), "EVIDENCE")
        reject("OTHER_PATH", dict(slot, path="zero"), bound, files, "SLOT")
        reject("OTHER_BOOK", slot, january["B" if m != "B" else "H"][1], files, "INPUT")
        name = "certificates.json" if m == "M" else "proof.json"
        changed = json.loads(files[name])
        if m == "M":
            last = changed["cases"]["once/binary64"]["proof"]
            last["turnover"] = str(Fraction(last["turnover"])+1)
        else:
            changed[-1]["c"][0] = str(Fraction(changed[-1]["c"][0])+1)
        reject("LAST_PROOF_CHANGED", slot, bound, dict(files, **{name:encode(changed)}), "CERTIFICATES")
        doc = json.loads(files[name])
        if m == "M":
            del doc["cases"]["once/binary64"]
        else:
            doc.pop()
        reject("THREE_CASES", slot, bound, dict(files, **{name:encode(doc)}), "CERTIFICATES", "UNKNOWN")
    slot, bound, files = january["H"]
    reject("FOREIGN", slot, bound, january["B"][2], "CERTIFICATES")
    reject("BYTE_CHANGE_ONLY", slot, bound, {k:v+b" " for k,v in files.items()}, "ARCHIVE_BINDING")
    changed = fixtures.samples.packet(root, slot, "OWN", change="CASH")
    reject("CHANGED_ACCOUNT", slot, changed, files, "INPUT")
    return results


def author_tests():
    source.audit(ROOT)
    january, february = examples(ROOT)
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        certs = [positive(ROOT, work, item) for item in january.values()]
        errors = refusals(ROOT, work, january, february)
        require(not list(work.iterdir()), "unexpected files after checks")
        print("PASS", len(certs), "January controls,", len(errors), "expected refusals")


if __name__ == "__main__":
    author_tests()
