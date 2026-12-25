"""Авторские проверки допуска входов. Процессы ограничены проверками inspect и check"""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r34.results.astra import pins, preflight as pre
from research.hq_reviews.r34.results.astra.pins import HQ, check, digest, read
from research.hq_reviews.r34.boundary import prepare


@contextmanager
def checks_only():
    opened, popen = Path.open, subprocess.Popen
    calls = []

    def guarded(path, *args, **kwargs):
        if "/pilot/nominal/" in str(path) or path.name in ("targets.csv", "march.csv", "orders.csv", "fills.csv"):
            raise AssertionError("archived answer or future slice in stage")
        return opened(path, *args, **kwargs)

    def verify(cmd, *args, **kwargs):
        action = Path(cmd[4]).name, cmd[5]
        if (tuple(cmd[:4]) != (sys.executable, "-I", "-S", "-B")
                or action not in (("boundary.py", "inspect"), ("worker.py", "check"))):
            raise AssertionError("unexpected process")
        calls.append(action)
        return popen(cmd, *args, **kwargs)

    with patch.object(Path, "open", guarded), patch("subprocess.Popen", verify):
        yield calls


def with_files(bound, **changes):
    return replace(bound, packet=replace(bound.packet, files={**bound.packet.files, **changes}))


def stale_proof(root, model, packet):
    path = HQ / "r25/pilot/nominal/decisions" / (model+"_2020-01-31")
    name = "certificates.json" if model == "M" else "proof.json"
    raw = read(root, path / name)
    doc = json.loads(raw)
    if model == "M":
        key = [doc["model"], doc["signal"]]
        cases = list(doc["cases"].values())
    else:
        key = json.loads(read(root, path / "source.json"))["key"]
        cases = doc
    current = {row["matrix_sha256"] for row in json.loads(packet.lock)["matrices"].values()}
    check(key == [model, "2020-01-31"] and len(cases) == 4
          and all(case["matrix_sha256"] not in current for case in cases), "dated negative control")
    return {name:raw}


def negatives(root, inputs, work):
    results = []

    def reject(label, slot, bound, step, reason, status="STOP", used=False):
        folder = work / (slot["model"]+"_"+label)
        if used:
            folder.mkdir()
            (folder/"keep").write_bytes(b"existing")
        with checks_only() as calls:
            r = pre.stage(root, slot, bound, folder)
        check((r["step"], r["status"], r["reason"]) == (step, status, reason), (label, r))
        check(r["searches"] == 0 and not calls and not r["issued"] and "description" not in r
              and r["authorization"] == "NOT_GRANTED" and str(work) not in str(r), label)
        if used:
            check(list(folder.iterdir()) == [folder/"keep"] and (folder/"keep").read_bytes() == b"existing", label)
        else:
            check(not folder.exists(), label)
        results.append(dict(slot=slot["slot"], model=slot["model"], test=label, step=step, status=status,
                            reason=reason, searches=r["searches"], test_status="PASS"))

    for model,(slot, _, bound) in inputs.items():
        packet = bound.packet
        other = inputs["B" if model != "B" else "H"][2]
        reject("BOOK", slot, other, "INVENTORY", "foreign book or signal")
        reject("FORECAST", slot, with_files(bound, **{"forecast.json":other.packet.files["forecast.json"]}),
               "FILES", "forecast.json SHA-256")
        held = pre.coordinator.kelly.records(packet.files["holdings.csv"])
        row = next(item for item in held if int(item["held_shares"]) > 0)
        row["held_shares"] = str(int(row["held_shares"])+1)
        raw = pre.coordinator.intake.table(held, pre.coordinator.intake.HELD)
        changed = with_files(bound, **{"holdings.csv":raw})
        reject("SHARE", slot, changed, "FILES", "holdings.csv SHA-256")
        inv, lock = json.loads(bound.inventory), json.loads(packet.lock)
        inv["hashes"]["holdings.csv"] = lock["hashes"]["holdings.csv"] = digest(raw)
        resealed = replace(changed, inventory=pre.encode(inv), inventory_sha256=digest(pre.encode(inv)),
                           packet=replace(changed.packet, lock=pre.encode(lock)))
        reject("RESEALED", slot, resealed, "INVENTORY", "external inventory SHA-256")
        reject("NO_PIN", slot, replace(bound, inventory_sha256=None), "INVENTORY",
               "missing external inventory", "UNKNOWN")
        reject("OLD_PROOF", slot, with_files(bound, **stale_proof(root, model, packet)),
               "FILES", "unexpected file or evidence")
        matrices = dict(packet.matrices)
        matrices["once"] = matrices["separate"]
        reject("MATRIX", slot, replace(bound, packet=replace(packet, matrices=matrices)),
               "MATRICES", "once matrix file SHA-256")
        swapped = json.loads(packet.lock)
        swapped["ids"][:2] = reversed(swapped["ids"][:2])
        reject("ORDER", slot, replace(bound, packet=replace(packet, lock=pre.encode(swapped))),
               "INVENTORY", "packet lock SHA-256")
    slot, _, bound = inputs["H"]
    reject("REUSE", slot, bound, "WORK", "new work directory required", used=True)
    reject("OTHER_PATH", dict(slot, path="zero"), bound, "SLOT", "slot outside R34")
    reject("GRANT", dict(slot, authorization="GRANTED"), bound, "SLOT", "slot or authorization")
    reject("EXTERNAL_PIN", slot, replace(bound, inventory_sha256="0"*64), "INVENTORY", "external inventory SHA-256")
    short = dict(bound.packet.files)
    del short["marks.csv"]
    reject("MISSING_MARKS", slot, replace(bound, packet=replace(bound.packet, files=short)),
           "FILES", "missing input file", "UNKNOWN")
    return results


def author_tests():
    root = pins.ROOT
    pins.audit(root)
    inputs = {model:prepare(model) for model in "HBM"}
    with tempfile.TemporaryDirectory() as name:
        work = Path(name)
        for model, (slot, handoff, bound) in inputs.items():
            with checks_only() as calls:
                result = pre.stage(root, slot, bound, work/model)
            check(result["status"] == "PASS", result)
            expected = ("worker.py", "check") if model == "M" else ("boundary.py", "inspect")
            check(calls == [expected] and result["cases"] == pre.CASES and str(work) not in str(result),
                  "inspection only")
            check(result["inventory_sha256"] == digest(handoff.inventory) == bound.inventory_sha256
                  and result["description"]["executed"] is False and result["searches"] == 0, "inventory")
            generated = {p.relative_to(work/model).as_posix():digest(p.read_bytes())
                         for p in (work/model).rglob("*") if p.is_file()}
            check(generated == {**result["description"]["files_sha256"],
                                **{"input/"+k:v for k,v in result["hashes"].items()}}, "staged hashes")
        checks = negatives(root, inputs, work)
        # Проверяем отказ уже после подготовки, пока каталог еще не передан
        original = pre.coordinator.prepare
        def reorder(*args, **kwargs):
            job = original(*args, **kwargs)
            job["cases"] = list(reversed(job["cases"]))
            return job
        slot, _, bound = inputs["M"]
        with patch.object(pre.coordinator, "prepare", reorder), checks_only():
            bad = pre.stage(root, slot, bound, work/"post")
        check(bad["step"] == "RECEIPT" and bad["reason"] == "R29 case order"
              and bad["status"] == "STOP" and not (work/"post").exists(), "partial workspace")
        print("PASS 3 preparations,", len(checks), "input refusals, 1 receipt refusal")


if __name__ == "__main__":
    author_tests()
