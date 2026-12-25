"""Опись кода и входов на ревизии выдачи R34"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R34 = HQ / "r34"
INPUTS = R34 / "inputs"
MANIFEST = R34 / "results/astra/inputs.json"
PIN = "1651a5596375173c63910ec2028ea73a2f5db3eedbd95b002d1f3f2667721127"


class Refusal(ValueError):
    def __init__(self, reason, status):
        super().__init__(reason)
        self.reason, self.status = reason, status


def check(ok, reason, status="STOP"):
    if not ok:
        raise Refusal(reason, status)


def digest(raw):
    return sha256(raw).hexdigest()


def read(root, rel):
    path = root / rel
    check(not path.is_symlink(), "symlink "+str(rel))
    check(path.is_file(), "missing "+str(rel), "UNKNOWN")
    raw = path.read_bytes()
    expected = PIN if rel == MANIFEST else SPEC["sha256"][str(rel)]
    check(digest(raw) == expected, "SHA-256 "+str(rel))
    return raw


SPEC = json.loads(read(ROOT, MANIFEST))


def rows(root, rel):
    return list(csv.DictReader(io.StringIO(read(root, rel).decode("utf-8")), strict=True))


def audit(root):
    read(root, MANIFEST)
    check(json.loads(read(root, R34 / "inputs.json"))["roles"] == SPEC["roles"], "R33 versions")
    declared = {}
    for line in read(root, INPUTS / "handoff.sha256").decode().splitlines():
        pin, name = line.split()
        check(name not in declared, "duplicate handoff")
        declared[name] = pin
    for kit in (INPUTS / "kit.csv", HQ / "r33/inputs/kit.csv"):
        for row in rows(root, kit):
            name, pin = row["path"], row["sha256"]
            if name in SPEC["sha256"]:
                check(declared.setdefault(name, pin) == pin, "kit conflict "+name)
    for name, pin in SPEC["sha256"].items():
        if name.startswith(str(INPUTS)+"/") and not name.endswith("/handoff.sha256"):
            check(name in declared, "unlisted input "+name)
        check(declared.get(name, pin) == pin, "wrong handoff "+name)
        # Архивные свидетельства открывают только отрицательные тесты
        if "/pilot/nominal/" not in name:
            read(root, name)
