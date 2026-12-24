"""Опись R32 и сверка разрешенных входов Astra"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R32 = HQ / "r32"
PRIOR = HQ / "r31/results/astra"
MANIFEST = R32 / "results/astra/inputs.json"
PIN = "29355fa4af8024cf6ee6c13c72167ce576f73ea614f47919a9a6f9e0b195867e"


def read(root, rel):
    path = Path(root) / rel
    raw = path.read_bytes()
    expected = PIN if rel == MANIFEST else SPEC["sha256"][str(rel)]
    if path.is_symlink() or sha256(raw).hexdigest() != expected:
        raise ValueError(f"{rel} SHA-256")
    return raw


SPEC = json.loads(read(ROOT, MANIFEST))


def rows(root, rel):
    return list(csv.DictReader(io.StringIO(read(root, rel).decode("utf-8")), strict=True))


def audit(root):
    read(root, MANIFEST)
    if json.loads(read(root, R32 / "inputs.json"))["roles"]["astra"] != SPEC["astra"]:
        raise ValueError("R31 Astra")
    lines = read(root, R32 / "inputs/handoff.sha256").decode().splitlines()
    declared = {name: pin for pin, name in (line.split() for line in lines)}
    for folder in (R32, HQ / "r31"):
        for row in rows(root, folder / "inputs/kit.csv"):
            name, pin = row["path"], row["sha256"]
            if name in SPEC["sha256"] and declared.setdefault(name, pin) != pin:
                raise ValueError(f"{name} conflicting kits")
    for name, pin in SPEC["sha256"].items():
        if declared.get(name, pin) != pin:
            raise ValueError(f"{name} handoff")
        # Данные проверяют закрепленные загрузчики при чтении нужного входа
        if name.endswith((".py", "/inputs.json", "/manifest.json")):
            read(root, name)
