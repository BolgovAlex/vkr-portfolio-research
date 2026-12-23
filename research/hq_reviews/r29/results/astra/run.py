"""Одна сборка координатора без торговых вызовов"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r29.results.astra import coordinator as c
from research.hq_reviews.r29.results.astra.contract import (
    ARCHIVE, ERRORS, R28, R29, Refusal, Schedule, audit, digest, identity, require, rows, unique,
)
from research.hq_reviews.r29.results.astra.samples import sample
from research.hq_reviews.r29.results.astra.test_coordinator import reject, tests

HASHES = "ledger_sha256 bound_sha256 inventory_sha256 packet_lock_sha256"
HEADERS = {
    "schedule": "slot path model signal previous_slot previous_key execution method forecast_sha256 "
                "representations authorization schedule_status search",
    "replay": "slot path model signal mode "+HASHES+" positions prepare evidence certificates targets "
              "targets_sha256 r27_match searches search",
    "early": "slot path model signal scope change source_status nav_usd positions "+HASHES+
             " replay own_prepare evidence targets old_inventory old_proof search",
    "tests": "case path slot model signal observed reason test_status",
    "issues": "slot path model signal change action status reason expected",
}


def schedule(root, data):
    sequence = Schedule(root)
    slots = rows(root, R29 / "inputs/slots.csv")
    keys = {}
    for slot in slots:
        previous = keys.get(slot["previous_slot"])
        key = sequence.step(slot, previous)
        keys[slot["slot"]] = key
        data["schedule"].append(dict(slot=slot["slot"], path=slot["path"], model=slot["model"],
            signal=slot["signal"], previous_slot=slot["previous_slot"],
            previous_key="/".join(previous) if previous else "", execution=slot["execution"],
            method=slot["method"], forecast_sha256=slot["forecast_sha256"],
            representations=slot["representations"], authorization=slot["authorization"],
            schedule_status="PASS", search="NOT_RUN"))
    sequence.finish()
    return slots


def command(job, change):
    return {**{k: job[k] for k in ("path", "slot", "model", "signal", "mode", "packet_lock_sha256",
                                  "command", "authorization")}, "change": change}


def report_issue(data, slot, change, action, exc, expected):
    detail = type(exc).__name__ if isinstance(exc, OSError) else getattr(exc, "reason", str(exc))
    data["issues"].append(dict(slot=slot.get("slot", ""), path=slot.get("path", ""), model=slot.get("model", ""),
        signal=slot.get("signal", ""), change=change, action=action, status=getattr(exc, "status", "STOP"),
        reason=detail, expected=expected))


def replay(root, slot, work, data, commands):
    _, m, t, n = identity(slot)
    value = sample(root, slot, archive=True)
    job = c.prepare(root, slot, value, work / ("archive_"+n), mode="REPLAY")
    out = work / ("verified_"+n)
    directory = root / ARCHIVE / "decisions" / f"{m}_{t}"
    result = c.verify(root, slot, value, directory, out, mode="REPLAY")
    control = unique(rows(root, R29 / "inputs/transfers.csv"), m, t)
    require(all(job[k] == result[k] == control[k] for k in ("ledger_sha256", "bound_sha256", "packet_lock_sha256"))
            and result["inventory_sha256"] == digest(value.inventory) == control["bound_sha256"]
            and int(control["positions"]) == job["positions"] == result["targets"]
            and result["targets_sha256"] == digest((out / "targets.csv").read_bytes()),
            identity(slot), "archived receipt")
    if m != "M":
        previous = unique(rows(root, R28 / "results/astra/output/readiness.csv"), m, t)
        require(previous["inventory_sha256"] == result["packet_lock_sha256"] != result["inventory_sha256"],
                identity(slot), "R28 lock control")
    data["replay"].append(dict(result, positions=job["positions"], prepare="PASS", evidence="PASS",
                               r27_match="PASS", search="NOT_RUN"))
    commands.append(command(job, "NONE"))


def january(root, slot, case, work, data, commands):
    _, m, t, n = identity(slot)
    change = case["change"]
    row = dict(slot=n, path=slot["path"], model=m, signal=t, scope=case["scope"], change=change,
               nav_usd=case["nav_usd"], positions=case["positions"], source_status=case["r28_bind"], search="NOT_RUN")
    if change == "NONE":
        archived = unique(data["replay"], m, t)
        require(archived["ledger_sha256"] == case["inventory_sha256"] and case["r28_bind"] == "PASS",
                identity(slot), "saved January")
        row.update({k: archived[k] for k in HASHES.split()})
        row.update(replay="PASS", own_prepare="NOT_RUN", evidence="PASS", targets=archived["targets"],
                   old_inventory="NOT_RUN", old_proof="NOT_RUN")
    else:
        value = sample(root, slot, change)
        require(case["r28_bind"] == "STOP" and value.inventory_sha256 == case["inventory_sha256"],
                identity(slot), "changed January")
        job = c.prepare(root, slot, value, work / (m+"_"+change), mode="OWN")
        require(job["positions"] == int(case["positions"]) and job["ledger_sha256"] == job["bound_sha256"]
                and digest((Path(job["cwd"]) / "input/state.csv").read_bytes()) == job["hashes"]["state.csv"],
                identity(slot), "OWN positions or state")
        commands.append(command(job, change))
        row.update({k: job[k] for k in HASHES.split()})
        old = sample(root, slot)
        stale = replace(value, inventory=old.inventory, inventory_sha256=old.inventory_sha256)
        directory = root / ARCHIVE / "decisions" / f"{m}_{t}"
        target = work / "forbidden"
        checks = (
            ("replay", lambda: c.prepare(root, slot, value, target, mode="REPLAY"), "STOP", "archive binding"),
            ("old_inventory", lambda: c.prepare(root, slot, stale, target, mode="OWN"), "STOP", "inventory mismatch"),
            ("old_proof", lambda: c.verify(root, slot, value, directory, target, mode="OWN"), "STOP", "no transfer"),
            ("evidence", lambda: c.verify(root, slot, value, None, target, mode="OWN"), "UNKNOWN", "no evidence"),
        )
        for name, call, status, reason in checks:
            exc = reject(call, status, reason, target)
            report_issue(data, slot, change, name, exc, 1)
            row[name] = exc.status
        row.update(own_prepare="PASS", targets=0)
    data["early"].append(row)


def build(root, data, commands):
    audit(root)
    slots = schedule(root, data)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for slot in slots[:6]:
            replay(root, slot, work, data, commands)
        cases = rows(root, R29 / "inputs/january.csv")
        for case in cases:
            slot = unique(slots[:6], case["model"], case["signal"])
            january(root, slot, case, work, data, commands)
        data["tests"] = tests(root, work)
    require(len(data["replay"]) == 6 and sum(r["targets"] for r in data["replay"]) == 106
            and sum(r["certificates"] for r in data["replay"]) == 24
            and {(r["model"], r["change"]) for r in data["early"]} ==
                {(m, change) for m in "HBM" for change in ("NONE", "CASH", "SHARE")}
            and len(data["early"]) == 9 and len(data["issues"]) == 24 and len(commands) == 12,
            "coverage", "archive or January coverage")


def run(root, out):
    out.mkdir()
    data, commands = {name: [] for name in HEADERS}, []
    status, env = "PASS", {}
    try:
        env = c.environment(root)
        build(root, data, commands)
    except (*ERRORS, AssertionError) as exc:
        status = getattr(exc, "status", "STOP")
        report_issue(data, {}, "", "build", exc, 0)
    for name, header in HEADERS.items():
        (out / (name+".csv")).write_bytes(c.intake.table(data[name], header.split()))
    def emit(name, obj):
        (out / name).write_text(json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    emit("commands.json", dict(environment=env, jobs=commands))
    summary = dict(interface_status=status, authorization="NOT_GRANTED", new_convergence="UNKNOWN",
        rows={k: len(v) for k, v in data.items()}, new_targets=0, searches=0, trades=0, annual_paths=0,
        verified_targets=sum(r["targets"] for r in data["replay"]),
        verified_certificates=sum(r["certificates"] for r in data["replay"]),
        changed_own_prepared=sum(r["own_prepare"] == "PASS" for r in data["early"]),
        sha256={p.name: digest(p.read_bytes()) for p in sorted(out.iterdir())})
    emit("result.json", summary)
    print(status, summary["rows"], summary["verified_targets"])
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[status]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
