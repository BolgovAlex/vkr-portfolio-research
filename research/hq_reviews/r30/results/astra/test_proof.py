"""Приемочные случаи для границ между входом, математикой и происхождением"""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r30.results.astra import proof, samples, test_journal
from research.hq_reviews.r30.results.astra.contract import (
    Calendar, R30, audit, coordinator, digest, encode, identity, require, rows,
)


def diagnostic(root, slot, pin, evidence, work, name, stage, *, mode="OWN", status="STOP",
               math="NOT_RUN", count=0, source=None, reason=""):
    key = identity(slot)
    try:
        proof.verify(root, slot, pin, evidence, work, mode=mode)
    except proof.Refusal as exc:
        require(exc.key == key and exc.stage == stage and exc.status == status and reason in exc.reason
                and exc.math_status == math and exc.certificates == count and not any(work.iterdir()),
                key, name+" unexpected refusal "+str((exc.stage, exc.status, exc.math_status, exc.certificates, exc.reason)))
        item = dict(slot=slot["slot"], path=slot["path"], model=slot["model"], signal=slot["signal"], mode=mode,
                    case=name, stage=exc.stage, action_status=exc.status, reason=exc.reason,
                    math_status=exc.math_status, certificates=exc.certificates, decision_issued=0, targets=0,
                    last_input_signal=slot["signal"] if stage != "INPUT" else "",
                    authorization="NOT_GRANTED", test_status="PASS")
        if stage != "INPUT":
            state, = coordinator.kelly.records(pin.packet.files["state.csv"])
            item.update(nav_usd=state["nav_usd"], inventory_sha256=pin.inventory_sha256,
                        packet_lock_sha256=digest(pin.packet.lock))
        if source is not None:
            require(item["nav_usd"] == source["nav_usd"] and item["inventory_sha256"] == source["inventory_sha256"]
                    and item["packet_lock_sha256"] == source["packet_lock_sha256"] and source["own_prepare"] == "PASS"
                    and source["archive_proof_in_own"] == "STOP" and source["search"] == "NOT_RUN",
                    key, "R30 early control")
            item.update(source_own_prepare=source["own_prepare"], source_replay_bind=source["replay_bind"],
                        source_archive_proof_in_own=source["archive_proof_in_own"])
        return item
    raise AssertionError((name, key, "unexpected targets or document"))


def tests(root, work):
    controls = {(r["model"], r["change"]): r for r in rows(root, R30 / "inputs/early.csv")}
    require(len(controls) == 9, "early", "controls")
    result = []
    slots = Calendar(root).slots
    for slot in slots[3:6]:
        m = slot["model"]
        evidence = samples.archive(root, slot)
        own = samples.packet(root, slot, "OWN")
        scaled = samples.scaled(root, slot, own)
        archive = samples.packet(root, slot, "REPLAY")
        scratch = work / m

        def probe(name, pin, folder, stage, **kwargs):
            result.append(diagnostic(root, slot, pin, folder, scratch, name, stage, **kwargs))

        for change in ("NONE", "CASH", "SHARE"):
            pin = own if change == "NONE" else samples.packet(root, slot, "OWN", change)
            if change == "NONE":
                probe(change, pin, evidence, "AUTHORIZATION", math="PASS", count=4,
                      reason="NOT_GRANTED", source=controls[m, change])
            else:
                probe(change, pin, evidence, "MATH", math="STOP", source=controls[m, change])
                probe("REPLAY_"+change, pin, evidence, "INPUT", mode="REPLAY", reason="archive binding")

        require(scaled.packet.lock != own.packet.lock and scaled.packet.matrices == own.packet.matrices,
                identity(slot), "scale control")
        probe("SCALED", scaled, evidence, "AUTHORIZATION", math="PASS", count=4, reason="NOT_GRANTED")
        probe("MISSING", own, None, "EVIDENCE", status="UNKNOWN", math="UNKNOWN", reason="no evidence")
        probe("FOREIGN_INVENTORY", replace(own, inventory=scaled.inventory), evidence, "INPUT", reason="external")
        matrices = dict(own.packet.matrices)
        matrices["once"] = matrices["once"] + b"\n"
        bad = replace(own, packet=replace(own.packet, matrices=matrices))
        probe("MATRIX_FILE", bad, evidence, "INPUT", reason="matrices")

        with tempfile.TemporaryDirectory(dir=work) as folder:
            altered = Path(folder)
            for file in evidence.iterdir():
                if file.name in (*coordinator.kelly.legacy.EVIDENCE, "certificates.json"):
                    (altered / file.name).write_bytes(file.read_bytes())
            proof_file = altered / ("certificates.json" if m == "M" else "proof.json")
            data = json.loads(proof_file.read_bytes())
            fourth = data["cases"]["once/binary64"] if m == "M" else data[3]
            fourth["matrix_sha256"] = "0"*64
            proof_file.write_bytes(encode(data))
            probe("FOURTH_MATRIX", own, altered, "MATH", math="STOP", count=3)
            proof_file.write_bytes((evidence/proof_file.name).read_bytes())
            # Сохраняем численную задачу и меняем только свидетельство происхождения
            source_file = proof_file if m == "M" else altered/"source.json"
            changed = json.loads(source_file.read_bytes())
            if m == "M":
                changed["search_calls"] = 3
            else:
                changed["sha256"]["state.csv"] = "0"*64
            source_file.write_bytes(encode(changed))
            probe("ALTERED_ORIGIN", archive, altered, "REPLAY", mode="REPLAY",
                  math="PASS", count=4, reason="archived evidence")
        zero = slots[int(slot["slot"])+35]
        result.append(diagnostic(root, zero, archive, evidence, scratch, "FIXED_PACKET", "INPUT",
                                 mode="REPLAY", reason="archive scope"))
    return result


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    audit(root)
    with tempfile.TemporaryDirectory() as work:
        print("PASS", len(tests(root, Path(work))), "diagnostics", len(test_journal.tests(root)), "journal")
