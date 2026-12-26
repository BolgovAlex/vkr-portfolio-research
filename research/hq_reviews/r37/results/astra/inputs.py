"""Опись входов Astra на стартовой ревизии R37"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R37 = HQ / "r37"
R36 = HQ / "r36"
MANIFEST = R37 / "results/astra/inputs.json"
PIN = "913b9b4b21a5f08929ca0ae794865a8ebe55eb79e22a3bd24bcf5e1096b4d0ad"


def digest(data):
    return sha256(data).hexdigest()


def read(path):
    raw = (ROOT / path).read_bytes()
    expected = PIN if path == MANIFEST else SPEC["sha256"][str(path)]
    if (ROOT / path).is_symlink() or digest(raw) != expected:
        raise ValueError(f"{path} SHA-256")
    return raw


SPEC = json.loads(read(MANIFEST))
sys.path.insert(0, str(ROOT))
for name in ("inputs.py", "inputs.json", "accept.py", "calculate.py"):
    read(R36 / "results/astra" / name)
from research.hq_reviews.r36.results.astra import accept as prior
from research.hq_reviews.r36.results.astra.inputs import JAN, FEB, encode, require, evidence, source


def kit(folder):
    raw = read(folder/"kit.csv")
    return csv.DictReader(io.StringIO(raw.decode()), strict=True)


def audit():
    require(json.loads(read(R37/"inputs.json"))["roles"]["astra"] == SPEC["astra"], "R36 Astra")
    pins = SPEC["sha256"]
    for folder in (R36 / "inputs", R37 / "inputs"):
        declared = [line.split() for line in read(folder/"handoff.sha256").decode().splitlines()]
        declared.extend((r["sha256"], r["path"]) for r in kit(folder))
        for pin, name in declared:
            if name in pins:
                require(pins[name] == pin, "HQ pin "+name)
    for path in pins:
        read(path)
