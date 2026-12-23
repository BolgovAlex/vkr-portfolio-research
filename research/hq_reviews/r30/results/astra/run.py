"""Одна сборка R30 по шести независимым решениям REPLAY и диагностике OWN"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r30.results.astra import proof, samples, test_journal, test_proof
from research.hq_reviews.r30.results.astra.contract import (
    Calendar, PRIOR, R30, audit, coordinator, digest, identity, require, rows, unique,
)


HEADERS = {
    "receipts": "slot path model signal previous_slot mode ledger_sha256 bound_sha256 packet_lock_sha256 "
                "targets_sha256 decision_sha256 math_status certificates provenance targets cell hold authorization",
    "diagnostics": "slot path model signal mode case source_own_prepare source_replay_bind source_archive_proof_in_own "
                   "nav_usd inventory_sha256 packet_lock_sha256 last_input_signal stage math_status certificates "
                   "authorization action_status reason decision_issued targets test_status",
    "journal": "case scope expected observed action key reason accepted last_accepted authorization test_status",
}


def replay(root, slot, work, out):
    key = path, model, signal, n = identity(slot)
    value = samples.packet(root, slot, "REPLAY")
    result = proof.verify(root, slot, value, samples.archive(root, slot), work, mode="REPLAY")
    require(set(result) == {"decision", "targets", "decision_sha256"}
            and all(type(result[k]) is bytes for k in ("targets", "decision")), key, "output schema")
    targets = coordinator.kelly.records(result["targets"])
    # Ожидания штаба используются только после получения решения
    control = unique(rows(root, PRIOR / "output/replay.csv"), model, signal)
    check = unique([r for r in rows(root, R30 / "inputs/short.csv") if r["path"] == path], model, signal)
    expected = dict(slot=slot, mode="REPLAY", **{k: control[k] for k in (*proof.FIELDS, "targets_sha256")})
    raw = json.dumps(expected, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    require(control["slot"] == n == check["slot"] and control["path"] == path
            and control["mode"] == check["role"] == "REPLAY"
            and control["certificates"] == "4" and control["evidence"] == "PASS"
            and control["bound_sha256"] == digest(value.inventory) == value.inventory_sha256
            and control["packet_lock_sha256"] == digest(value.packet.lock)
            and raw == result["decision"] and digest(raw) == result["decision_sha256"]
            and control["targets_sha256"] == digest(result["targets"])
            and len(targets) == int(control["targets"]) == int(check["verified_targets"])
            and len({r["security_id"] for r in targets}) == len(targets)
            and all((r["model"], r["signal"]) == (model, signal) and r["rule_status"] in ("CELL", "HOLD")
                    and int(r["target_shares"]) >= 0 for r in targets), key, "R29 or HQ comparison")
    (out / "decisions" / (n+".json")).write_bytes(result["decision"])
    return dict(json.loads(result["decision"]), slot=n, path=path, model=model, signal=signal,
                previous_slot=slot["previous_slot"], decision_sha256=result["decision_sha256"],
                math_status="PASS", certificates=4, provenance="REPLAY", targets=len(targets),
                cell=sum(r["rule_status"] == "CELL" for r in targets),
                hold=sum(r["rule_status"] == "HOLD" for r in targets), authorization=slot["authorization"])


def build(root, out, data):
    audit(root)
    slots = Calendar(root).slots
    require(all(s["authorization"] == "NOT_GRANTED" for s in slots), "schedule", "budget")
    with tempfile.TemporaryDirectory() as work:
        for slot in slots[:6]:
            data["receipts"].append(replay(root, slot, Path(work), out))
        data["diagnostics"] = test_proof.tests(root, Path(work))
        data["journal"] = test_journal.tests(root)
    receipts = data["receipts"]
    require(len(receipts) == len({r["decision_sha256"] for r in receipts}) == 6
            and sum(r["targets"] for r in receipts) == 106
            and sum(r["ledger_sha256"] != r["bound_sha256"] for r in receipts) == 4,
            "replay", "document or target coverage")
    for name in ("diagnostics", "journal"):
        cases = data[name]
        require(len(cases) == len({(r.get("model"), r["case"]) for r in cases})
                and all(r["test_status"] == "PASS" for r in cases), name, "coverage")


def run(root, out):
    out.mkdir()
    (out / "decisions").mkdir()
    data = {k: [] for k in HEADERS}
    status, reason = "PASS", ""
    try:
        build(root, out, data)
    except (ValueError, KeyError, TypeError, IndexError, AssertionError, OSError) as exc:
        status = getattr(exc, "status", "STOP")
        reason = exc.strerror if isinstance(exc, OSError) else str(exc)
    for name, header in HEADERS.items():
        (out / (name+".csv")).write_bytes(coordinator.intake.table(data[name], header.split()))
    receipts = data["receipts"]
    info = dict(status=status, reason=reason, authorization="NOT_GRANTED", new_convergence="UNKNOWN",
                searches=0, new_trades=0, new_targets=0, annual_paths=0,
                rows={k: len(v) for k,v in data.items()},
                replay={k: sum(r[k] for r in receipts) for k in ("certificates","targets","cell","hold")},
                different_inventories=sum(r["ledger_sha256"] != r["bound_sha256"] for r in receipts),
                sha256={str(p.relative_to(out)): digest(p.read_bytes()) for p in sorted(out.rglob("*")) if p.is_file()})
    (out / "result.json").write_text(json.dumps(info, indent=2, ensure_ascii=False, sort_keys=True)+"\n", encoding="utf-8")
    print(status, info["rows"], info["replay"], reason)
    return {"PASS": 0, "STOP": 2, "UNKNOWN": 3}[status]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
