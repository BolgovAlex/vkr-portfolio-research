"""Опись R35, проверка собственного входа и привязка к готовой задаче R34"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
PREVIOUS = HQ / "r34/results/astra"
JANUARY = HQ / "r32/results/astra/output/steps.csv"
MANIFEST = HQ / "r35/results/astra/inputs.json"
PIN = "22dad899da23e0db03ea8e86786be4d16d7af1b103bbffb8baac6660046974fd"
JAN, FEB = "2020-01-31", "2020-02-28"


def digest(raw):
    return sha256(raw).hexdigest()


def read(root, rel):
    path = root / rel
    raw = path.read_bytes()
    expected = PIN if rel == MANIFEST else SPEC["sha256"][str(rel)]
    if path.is_symlink() or digest(raw) != expected:
        raise ValueError(f"{rel} SHA-256")
    return raw


SPEC = json.loads(read(ROOT, MANIFEST))
sys.path.insert(0, str(ROOT))
for module in ("preflight.py", "pins.py", "inputs.json"):
    read(ROOT, PREVIOUS / module)

from research.hq_reviews.r34.results.astra import preflight as pre
from research.hq_reviews.r34.results.astra.pins import check as require
from research.hq_reviews.r29.results.astra.contract import Calendar, unique


def rows(root, rel):
    return list(csv.DictReader(io.StringIO(read(root, rel).decode("utf-8")), strict=True))


def audit(root):
    read(root, MANIFEST)
    require(json.loads(read(root, HQ / "r35/inputs.json"))["roles"]["astra"] == SPEC["astra"], "R34 version")
    declared = {}
    for folder in (HQ / "r35/inputs", HQ / "r34/inputs"):
        for line in read(root, folder / "handoff.sha256").decode().splitlines():
            pin, name = line.split()
            require(declared.setdefault(name, pin) == pin, "conflicting handoff "+name)
        for row in rows(root, folder / "kit.csv"):
            name, pin = row["path"], row["sha256"]
            if name in SPEC["sha256"]:
                require(declared.setdefault(name, pin) == pin, "conflicting kits "+name)
    for name,pin in SPEC["sha256"].items():
        require(declared.get(name, pin) == pin, "mismatched pin "+name)
        # Архивные входы читает поставщик, готовые количества сверяются только после вычисления
        if "/pilot/nominal/" not in name and name != str(JANUARY):
            read(root, name)


def january(root, slot, bound):
    Calendar(root).check(slot)
    ref = SPEC["january"][slot["slot"]]
    require((slot["model"], slot["signal"]) == (ref["model"], ref["signal"]), "January key")
    require(type(bound) is pre.coordinator.adapter.PinnedPacket and type(bound.packet) is pre.coordinator.intake.Packet,
            "PinnedPacket required")
    require(bound.inventory is not None and bound.inventory_sha256 is not None, "missing inventory pin", "UNKNOWN")
    require(type(bound.inventory) is bytes and type(bound.inventory_sha256) is str
            and digest(bound.inventory) == bound.inventory_sha256 == ref["ledger_sha256"], "January inventory")
    packet = bound.packet
    require((packet.model, packet.signal) == (slot["model"], JAN) and type(packet.lock) is bytes
            and digest(packet.lock) == ref["packet_lock_sha256"], "January packet or book")
    require(type(packet.files) is dict and packet.files.keys() == pre.FILES
            and all(type(raw) is bytes for raw in packet.files.values())
            and {n:digest(raw) for n,raw in packet.files.items()} == json.loads(bound.inventory)["hashes"],
            "January file hashes")
    return ref


def february(root, slot, bound):
    # Сверяем принятые входы без повторной сборки рабочего каталога решателя
    ref, forecast = pre._reference(root, slot)
    lock, hashes = pre._inventory(root, bound, ref)
    sizes = pre._files(root, bound.packet, hashes, lock, ref)
    pre._matrices(bound.packet, lock, forecast)
    base = PREVIOUS / "output"
    job = unique(rows(root, base / "jobs.csv"), slot["model"], FEB)
    require(all(job[k] == slot[k] for k in ("path", "model", "slot", "previous_slot", "method", "authorization"))
            and job["mode"] == "OWN" and job["status"] == "PASS" and job["step"] == "PREPARED"
            and job["representations"] == "4" and job["searches"] == "0" and job["submission"] == "STOP"
            and job["proof_status"] == "UNKNOWN", "R34 job")
    for field in ("account_sha256", "snapshot_sha256", "queue_sha256", "inventory_sha256",
                  "forecast_sha256", "packet_lock_sha256"):
        require(job[field] == ref[field], "R34 "+field)
    require(job["ledger_sha256"] == job["bound_sha256"] == job["inventory_sha256"]
            and all(job[k] == str(v) for k,v in sizes.items())
            and all(job[name.split(".")[0]+"_sha256"] == pin for name,pin in hashes.items())
            and job["order_sha256"] == forecast["order_sha256"], "R34 input identity")
    command = json.loads(read(root, base / "commands.json"))[slot["slot"]]
    require(digest(pre.encode(command)) == job["command_sha256"] and command["input_sha256"] == hashes
            and command["packet_lock_sha256"] == ref["packet_lock_sha256"] and command["executed"] is False
            and command["authorization"] == "NOT_GRANTED", "R34 command description")
    cases = [r for r in rows(root, base / "cases.csv") if r["slot"] == slot["slot"]]
    require([r["interpolation"]+"/"+r["current"] for r in cases] == pre.CASES, "R34 representation order")
    for case in cases:
        mode = case["interpolation"]
        require(all(case[k] == job[k] for k in ("model", "signal", "active", "weight", "scenarios", "order_sha256",
                                                "command_sha256", "authorization", "status", "searches"))
                and case["matrix_sha256"] == forecast[mode+"_sha256"]
                and case["matrix_file_sha256"] == digest(bound.packet.matrices[mode]), "R34 matrix "+mode)
    return job
