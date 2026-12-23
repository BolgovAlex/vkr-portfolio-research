"""Опись входов R30 и формат документа передачи"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
R30 = Path("research/hq_reviews/r30")
R29 = R30.parent / "r29"
ROLE = R30 / "results/astra"
PRIOR = R29 / "results/astra"
PIN = "a3c5be5cb71fad8ce5d696f4fbfebecf1dc3a144ff51bb83e593028407f8783c"


def digest(data):
    return sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def read(root, rel):
    path = Path(root) / rel
    raw = path.read_bytes()
    expected = PIN if str(rel) == str(ROLE / "inputs.json") else SPEC["sha256"].get(str(rel))
    if path.is_symlink() or digest(raw) != expected:
        raise ValueError(f"{rel} SHA-256")
    return raw


def rows(root, rel):
    return list(csv.DictReader(io.StringIO(read(root, rel).decode("utf-8")), strict=True))


SPEC = json.loads(read(ROOT, ROLE / "inputs.json"))
sys.path.insert(0, str(ROOT))
for name in ("contract.py", "coordinator.py", "inputs.json"):
    read(ROOT, PRIOR / name)

from research.hq_reviews.r29.results.astra import coordinator
from research.hq_reviews.r29.results.astra.contract import Calendar, Refusal, identity, require, unique


def audit(root):
    read(root, ROLE / "inputs.json")
    versions = json.loads(read(root, R30 / "inputs.json"))["roles"]
    for name, role in SPEC["roles"].items():
        require(versions[name] == role, name, "R29 version")
    handoff = read(root, R30 / "inputs/handoff.sha256").decode().splitlines()
    declared = {name: pin for pin, name in (line.split() for line in handoff)}
    for folder in (R30, R29):
        for row in rows(root, folder / "inputs/kit.csv"):
            name, pin = row["path"], row["sha256"]
            if name in SPEC["sha256"]:
                require(declared.setdefault(name, pin) == pin, name, "conflicting kits")
    for name, pin in SPEC["sha256"].items():
        require(declared.get(name, pin) == pin, name, "handoff mismatch")
        read(root, name)
