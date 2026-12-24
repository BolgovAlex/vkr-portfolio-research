"""R32, США. Только прямая передача TEST_ONLY в памяти"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r32.results.astra import pins

for name in ("contract.py", "attempt.py", "state.py", "derive.py"):
    pins.read(pins.ROOT, pins.PRIOR / name)

from research.hq_reviews.r31.results.astra import attempt, state
from research.hq_reviews.r31.results.astra.contract import (
    Calendar, coordinator, digest, encode, identity, journal, proof, require,
)


def _prior(saved, slot, previous, document_pin, end_pin, ledger):
    key = identity(slot)
    if not slot["previous_slot"]:
        require(previous is None and document_pin is None and end_pin is None, key, "unexpected previous")
        return None
    earlier = saved["journal"]["events"][2*(int(slot["previous_slot"])-1)]["slot"]
    require(type(previous) is dict and set(previous) == {"slot", "snapshot_sha256", "inventory_sha256"}
            and previous["slot"] == earlier and journal._hash(previous["snapshot_sha256"])
            and previous["inventory_sha256"] == ledger, key, "previous account or slot")
    raw = encode(previous)
    require(digest(raw) == document_pin, key, "previous document SHA-256")
    return dict(json.loads(raw), end_sha256=end_pin)


def _budget(i):
    m = i // 3
    return dict(decisions=72-i, kelly=192-4*(i-m), markowitz=96-4*m)


def _check_prefix(saved, calendar, budget, key):
    events = saved["journal"]["events"]
    ends = {}
    for i, result in enumerate(saved["results"]):
        begin, end = events[2*i:2*i+2]
        slot = calendar.slots[i]
        require(begin["slot"] == slot and begin["mode"] == "OWN" and begin["event"] == "BEGIN"
                and begin["previous_sha256"] == ends.get(slot["model"]), key, "prefix order")
        require(encode(begin["remaining"]) == encode(result["remaining"]) == encode(_budget(i)),
                key, "prefix budget")
        journal._end(end, begin, key)
        ends[slot["model"]] = digest(encode(end))
        pair = dict(begin_sha256=end["begin_sha256"], end_sha256=ends[slot["model"]])
        require(pair == saved["manifest"]["commitments"][i] and all(result[k] == v for k,v in pair.items())
                and result["step_status"] == "PASS", key, "prefix commitments")
    require(encode(budget) == encode(_budget(len(saved["results"]))), key, "current budget")


def _targets(job, report, key):
    # R31 оставляет только хеш. Из тех же данных получаем байты и сверяем до END
    seal = job["command"][-1] if job["model"] == "M" else ""
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(Path(__file__).with_name("emit.py").resolve()),
                           job["model"], seal], cwd=job["cwd"], capture_output=True)
    require(proc.returncode == 0 and digest(proc.stdout) == report["targets_sha256"]
            and len(coordinator.kelly.records(proc.stdout)) == report["size"], key, "target bytes")
    return proc.stdout


def _step(root, slot, packet, folder, report, attempt_pin, end_pin, prefix_pin, environment,
          runner, previous, document_pin):
    report["stage"] = "INPUT"
    calendar = Calendar(root)
    forecast = calendar.check(slot)
    key = identity(slot)
    require(slot["path"] == "nominal" and 1 <= int(slot["slot"]) <= 6, key, "short example only")
    require(attempt_pin == pins.SPEC["attempt_sha256"], key, "wrong attempt")
    saved, budget = state.resume(folder, attempt_pin, environment, prefix_pin, slot, end_pin, report)
    require((prefix_pin is None) == (slot["slot"] == "1"), key, "external prefix")
    _check_prefix(saved, calendar, budget, key)
    require(environment == coordinator.environment(root), key, "runtime or threads")
    with tempfile.TemporaryDirectory() as name:
        temp = Path(name)
        job = coordinator.prepare(root, slot, packet, temp / "job", mode="OWN")
        require(job["environment"] == environment and job["authorization"] == "NOT_GRANTED"
                and job["searches"] == 0, key, "preparation contract")
        prior = _prior(saved, slot, previous, document_pin, end_pin, job["ledger_sha256"])
        inputs = {k: job[k] for k in (*proof.FIELDS, "hashes", "matrices")}
        begin = dict(event="BEGIN", slot=slot, mode="OWN", inputs=inputs, previous_sha256=end_pin, remaining=budget)
        journal._inputs(begin, slot, forecast, end_pin, budget, coordinator.intake.Catalog(root))
        report.update(input_status="PASS", previous_sha256=end_pin, remaining=budget,
                      inventory={k: job[k] for k in proof.FIELDS}, stage="BEGIN")
        begin_pin, pending = state.begin(folder, saved, begin)
        report.update(begin_sha256=begin_pin, stage="RESPONSE")
        request = dict(scope="TEST_ONLY", authorization="NOT_GRANTED", attempt_sha256=attempt_pin,
                       begin_sha256=begin_pin, begin=begin)
        path = folder / "state.json"
        try:
            reply = runner(json.loads(encode(request)))
            require(digest(path.read_bytes()) == pending, key, "changed pending BEGIN")
            attempt._validate_response(reply, request, report, job, temp)
            directory = coordinator.ARCHIVE / "decisions" / (slot["model"]+"_"+slot["signal"])
            require(all(pins.SPEC["sha256"][str(directory / f)] == pin for f,pin in report["files"].items()),
                    key, "recorded evidence SHA-256")
            targets = _targets(job, report, key)
        except Exception as exc:
            attempt._failure(report, exc)
            if report["exit_code"] is not None:
                state.finish(folder, saved, report)
            raise attempt.Stopped(report) from exc
        report.update(step_status="PASS", stage="END", last_confirmed_date=slot["signal"],
                      last_confirmed_slot=slot["slot"])
        after = state.finish(folder, saved, report)
        prefix = path.read_bytes()
        require(digest(prefix) == after, key, "changed END")
        end = saved["journal"]["events"][-1]
        decision = encode(dict(slot=slot, mode="OWN", **report["inventory"], targets_sha256=digest(targets)))
        origin = encode(dict(scope="TEST_ONLY", authorization="NOT_GRANTED", attempt_sha256=attempt_pin,
                             decision_sha256=digest(decision), previous=prior, begin=begin, end=end))
        return dict(targets=targets, decision=decision, origin=origin, prefix=prefix)


def simulate(root, slot, packet, folder, *, attempt_sha256, previous_sha256, prefix_sha256, environment,
             runner, previous, previous_document_sha256, real_limit):
    """Один шаг с записью BEGIN до вызова поставщика. Отказ закрывает каталог попытки"""
    report = attempt._report(slot, "TEST_ONLY")
    with state.locked(folder) as work:
        stop = work / "stop.json"
        if stop.exists():
            raise attempt.Stopped(json.loads(stop.read_bytes()))
        try:
            require(type(real_limit) is dict and set(real_limit) == {"decisions", "kelly", "markowitz"}
                    and all(type(v) is int and v == 0 for v in real_limit.values()), "limit", "real limit")
            require(type(slot) is dict and callable(runner), "slot", "test callback and CSV slot required")
            return _step(Path(root).resolve(), dict(slot), packet, work, report, attempt_sha256, previous_sha256,
                         prefix_sha256, json.loads(encode(environment)), runner, previous, previous_document_sha256)
        except Exception as exc:
            if not isinstance(exc, attempt.Stopped):
                attempt._failure(report, exc)
            state.save(stop, report)
            raise attempt.Stopped(report) from exc
