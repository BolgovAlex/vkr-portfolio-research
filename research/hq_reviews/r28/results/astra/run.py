"""Одна сборка роли Astra на независимых входах США"""
import csv
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r28.results.astra import examples, kelly, test_kelly
from research.hq_reviews.r28.results.astra.kelly import (
    METHOD, MODES, R28, Refusal, Sources, digest, intake, pinned, records, require, select,
)
from research.hq_reviews.r27.results.astra.sources import NOMINAL, ROLE as ASTRA27

ERRORS = (ValueError, KeyError, TypeError, IndexError, OSError, ArithmeticError, csv.Error)
HEADERS = {
    "readiness": "signal model origin execution method source_status source_reason nav_usd positions active exits "
                 "inventory_sha256 lock_sha256 forecast_sha256 separate_sha256 once_sha256 interface_status "
                 "proof_status certificates targets searches new_convergence",
    "issues": "signal model security_id action status reason expected",
    "replay": "signal model certificates targets cell hold proof_sha256 targets_sha256 r25_verify r27_match",
    "tests": "case model signal security_id action expected observed reason test_status",
}


def problem(data, key, action, exc, expected=0):
    status = getattr(exc, "status", "UNKNOWN" if isinstance(exc, FileNotFoundError) else "STOP")
    detail = getattr(exc, "key", ())
    sid = detail[2] if isinstance(detail, tuple) and len(detail) > 2 else ""
    reason = type(exc).__name__ if isinstance(exc, OSError) else getattr(exc, "reason", str(exc))
    data["issues"].append(dict(model=key[0], signal=key[1], security_id=sid, action=getattr(exc, "action", action),
                               status=status, reason=reason, expected=expected))
    return status


def replay(source, packet, plan, out):
    key = packet.model, packet.signal
    directory = NOMINAL / "decisions" / "_".join(key)
    evidence = {n: source.read(directory / n) for n in kelly.legacy.EVIDENCE}
    verified = kelly.verify(source.root, packet, source.root / directory, out)
    actual = (out / "targets.csv").read_bytes()
    require(actual == evidence["targets.csv"] and verified["targets_sha256"] == digest(actual)
            and verified["certificates"] == 4 and verified["searches"] == 0
            and all(plan[k] == verified[k] for k in ("key", "hashes", "matrices", "positions", "modes")),
            key, "verify", "nominal mismatch")
    certs = [dict(signal=key[1], model=key[0], interp=p["interp"], current=p["current"],
                  matrix_sha256=p["matrix_sha256"], proof_sha256=digest(intake.encode(p)), status="PASS")
             for p in json.loads(evidence["proof.json"])]
    targets = records(actual)
    for name, rows in (("certificates", certs), ("targets", targets)):
        archived = records(pinned(source.root, ASTRA27 / "output" / (name+".csv")))
        prior = [r for r in archived if (r["model"], r["signal"]) == key]
        require(rows == prior, key, "verify", "R27 "+name)
    return dict(model=key[0], signal=key[1], certificates=len(certs), targets=len(targets),
                cell=sum(r["rule_status"] == "CELL" for r in targets),
                hold=sum(r["rule_status"] == "HOLD" for r in targets),
                proof_sha256=digest(evidence["proof.json"]), targets_sha256=digest(actual),
                r25_verify="PASS", r27_match="PASS")


def check_case(source, key, case, ready, probes, data, folder):
    m, t = key
    label = m+"_"+t
    saved = case is None
    row = dict(model=m, signal=t, origin="nominal" if saved else "pinned_synthetic",
               execution=source.catalog.calendar[t], method=METHOD[m], source_status="NOT_PROBED",
               interface_status="NOT_RUN", proof_status="NOT_RUN", searches=0, new_convergence="UNKNOWN",
               certificates=0, targets=0)
    data["readiness"].append(row)
    action = "prepare"
    try:
        prior = select(ready, *key)
        require(prior["state"] == ("SAVED" if saved else "CASH_ONLY_TEST")
                and prior["method"] == METHOD[m] and prior["execution"] == row["execution"]
                and prior["ready"] == "PASS" and prior["new_search"] == "NOT_RUN"
                and prior["evidence"] == ("PASS" if saved else "UNKNOWN"), key, "source", "R27 readiness")
        if saved:
            value = packet = source.packet(*key)
            row.update(source_status=prior["ready"], inventory_sha256=digest(packet.lock))
        else:
            value = examples.issue(source, case)
            packet = value.packet
            row.update(inventory_sha256=value.inventory_sha256)
            for probe in probes:
                if (probe["model"], probe["signal"]) == key and probe["fe_shares"] == case["positions"][0]["held_shares"]:
                    require(probe["nav_usd"] == case["state"]["nav_usd"], key, "source", "R27 probe")
                    row.update(source_status=probe["r27_prepare"], source_reason=probe["reason"])
        work, out = folder / label, folder / ("verified_"+label)
        plan = kelly.prepare(source.root, value, work)
        state, = records(packet.files["state.csv"])
        ids = json.loads(packet.lock)["ids"]
        held = records(packet.files["holdings.csv"])
        require(plan["key"] == list(key) and plan["searches"] == 0 and not (work / "evidence").exists()
                and plan["modes"] == [[i, c] for i in MODES for c in ("exact", "binary64")]
                and (work / plan["argv"][4]).is_file() and len(held) == plan["positions"]
                and plan["hashes"] == {p.name: digest(p.read_bytes()) for p in (work / "input").iterdir()}
                and plan["hashes"] == {n: digest(raw) for n, raw in packet.files.items()}
                and all(digest((work / f).read_bytes()) == sha for f, sha in plan["dependencies"].items()),
                key, "inspect", "staged problem")
        if case:
            positive = [{k: r[k] for k in intake.HELD[:-1]} for r in held if int(r["held_shares"]) > 0]
            require(state == case["state"] and positive == case["positions"] and len(held) == 17,
                    key, "inspect", "nonempty fixture")
        row.update(nav_usd=state["nav_usd"], positions=len(held), active=len(ids), exits=len(held)-len(ids),
                   lock_sha256=digest(packet.lock), forecast_sha256=plan["hashes"]["forecast.json"],
                   separate_sha256=plan["matrices"]["separate"], once_sha256=plan["matrices"]["once"],
                   interface_status="PASS")
        action = "verify"
        if saved:
            result = replay(source, packet, plan, out)
            data["replay"].append(result)
            row.update(proof_status="PASS", certificates=result["certificates"], targets=result["targets"])
        else:
            try:
                kelly.verify(source.root, value, work / "evidence", out)
            except Refusal as exc:
                require(exc.key == key and exc.status == "UNKNOWN" and exc.reason == "no evidence"
                        and not out.exists(), key, action, "unexpected refusal or issued targets")
                row["proof_status"] = problem(data, key, action, exc, expected=1)
            else:
                raise Refusal(key, action, "accepted without evidence")
    except ERRORS as exc:
        row["interface_status" if action == "prepare" else "proof_status"] = problem(data, key, action, exc)


def build(root, data):
    examples.check_inputs(root)
    source = Sources(root)
    cases = examples.fixtures(source)
    ready = records(pinned(root, R28 / "inputs/ready.csv"))
    probes = records(pinned(root, R28 / "inputs/probe.csv"))
    with tempfile.TemporaryDirectory() as work:
        for t in source.catalog.calendar:
            for m in METHOD:
                check_case(source, (m, t), cases.get((m, t)), ready, probes, data, Path(work))
        data["tests"] = test_kelly.tests(source, Path(work))
    rows = data["readiness"]
    if not any(not i["expected"] for i in data["issues"]):
        require(len({(r["model"], r["signal"]) for r in rows}) == len(rows) == 24
                and sum(r["source_status"] == "STOP" for r in rows) == 2
                and len(data["issues"]) == 20 and len(data["replay"]) == 4
                and sum(r["certificates"] for r in rows) == 16 and sum(r["targets"] for r in rows) == 70,
                "run", "coverage", "decision or proof coverage")


def run(root, out):
    out.mkdir()
    data = {name: [] for name in HEADERS}
    try:
        build(root, data)
    except ERRORS as exc:
        problem(data, ("", ""), "build", exc)
    for name, header in HEADERS.items():
        (out / (name+".csv")).write_bytes(intake.table(data[name], header.split()))
    faults = [i["status"] for i in data["issues"] if not i["expected"]]
    status = "STOP" if "STOP" in faults else "UNKNOWN" if faults else "PASS"
    info = dict(interface_status=status, new_convergence="UNKNOWN", searches=0, trades=0, new_targets=0,
                nonempty_prepared=sum(r["origin"] == "pinned_synthetic" and r["interface_status"] == "PASS"
                                      for r in data["readiness"]),
                expected_missing=sum(i["expected"] for i in data["issues"]),
                verified={k: sum(r[k] for r in data["replay"]) for k in ("certificates", "targets", "cell", "hold")},
                rows={k: len(v) for k, v in data.items()},
                sha256={p.name: digest(p.read_bytes()) for p in sorted(out.iterdir())})
    (out / "result.json").write_text(json.dumps(info, sort_keys=True, indent=2)+"\n", encoding="utf-8")
    print(status, info["rows"], info["verified"])
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[status]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
