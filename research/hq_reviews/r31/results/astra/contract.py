"""Доверенные версии R31. Ответы nominal читают только поставщик примера и контроль REPLAY"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
R31 = Path("research/hq_reviews/r31")
R30 = R31.parent / "r30"
PRIOR = R30 / "results/astra"
ROLE = R31 / "results/astra"
PIN = "86e84d200c341fbdec2ba3fe4a65e71677214bfdf5e06983ef225827ea4b7d19"


def read(root, rel):
    path = Path(root) / rel
    raw = path.read_bytes()
    expected = PIN if str(rel) == str(ROLE / "inputs.json") else SPEC["sha256"].get(str(rel))
    if path.is_symlink() or sha256(raw).hexdigest() != expected:
        raise ValueError(f"{rel} SHA-256")
    return raw


def rows(root, rel):
    return list(csv.DictReader(io.StringIO(read(root, rel).decode("utf-8")), strict=True))


SPEC = json.loads(read(ROOT, ROLE / "inputs.json"))
sys.path.insert(0, str(ROOT))
for name in ("contract.py", "proof.py", "check_math.py", "journal.py", "inputs.json"):
    read(ROOT, PRIOR / name)

from research.hq_reviews.r30.results.astra import journal, proof
from research.hq_reviews.r30.results.astra.contract import (
    Calendar, Refusal, coordinator, digest, encode, identity, require, unique,
)


def audit(root):
    read(root, ROLE / "inputs.json")
    require(json.loads(read(root, R31 / "inputs.json"))["roles"]["astra"] == SPEC["astra"],
            "astra", "R30 version")
    handoff = read(root, R31 / "inputs/handoff.sha256").decode().splitlines()
    declared = {name: pin for pin, name in (line.split() for line in handoff)}
    for folder in (R31, R30):
        for row in rows(root, folder / "inputs/kit.csv"):
            name, pin = row["path"], row["sha256"]
            if name in SPEC["sha256"]:
                require(declared.setdefault(name, pin) == pin, name, "conflicting kits")
    for name, pin in SPEC["sha256"].items():
        require(declared.get(name, pin) == pin, name, "handoff mismatch")
        if "/pilot/nominal/" not in name:
            read(root, name)
