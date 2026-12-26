"""Доверенные файлы R36 и сверка описания трех задач без выполнения команд"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R36 = HQ / "r36"
HERE = R36 / "results/astra"
MANIFEST = HERE / "inputs.json"
PIN = "ffb73b4cc16641fb4cdac1526ab4cb4b566ef28f125c97f5c0574fe950030750"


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
for name in ("source.py", "evidence.py", "inputs.json"):
    read(HQ / "r35/results/astra" / name)
from research.hq_reviews.r35.results.astra import evidence, source
from research.hq_reviews.r35.results.astra.source import JAN, FEB, require

encode = source.pre.encode


def rows(path):
    return list(csv.DictReader(io.StringIO(read(path).decode()), strict=True))


def audit():
    require(json.loads(read(R36 / "inputs.json"))["roles"]["astra"] == SPEC["astra"], "R35 Astra")
    pins = SPEC["sha256"]
    for folder in (HQ / "r35/inputs", R36 / "inputs"):
        declared = [line.split() for line in read(folder/"handoff.sha256").decode().splitlines()]
        declared.extend((r["sha256"], r["path"]) for r in rows(folder/"kit.csv"))
        for pin, name in declared:
            if name in pins:
                require(pins[name] == pin, "HQ pin "+name)
    for path in pins:
        read(path)


def february(slot, bound):
    job = source.february(ROOT, slot, bound)
    attempt = json.loads(read(R36 / "inputs/attempt.json"))
    require(attempt["records"] == [] and attempt["authorization"] == "NOT_GRANTED"
            and attempt["scope"] == "PREPARATION_ONLY" and attempt["submission"] == "STOP"
            and attempt["available_searches"] == 0, "inactive attempt required")
    jobs = attempt["jobs"]
    require([(r["slot"], r["model"]) for r in jobs] == list(zip("789", "HBM")), "job order")
    key = slot["slot"]
    ref = jobs[int(key)-7]
    description = json.loads(read(source.PREVIOUS / "output/commands.json"))[key]
    expected = dict(description["files_sha256"])
    expected.update({"input/"+k:v for k,v in description["input_sha256"].items()})
    manifest = rows(R36 / "inputs/workspaces.csv")
    part = [r for r in manifest if r["slot"] == key]
    require(len(manifest) == 39 and len(part) == len(expected)
            and all(r["model"] == slot["model"] for r in part)
            and {r["path"]:r["sha256"] for r in part} == expected, "workspace files")
    require(ref == dict(slot=key, model=slot["model"], signal=FEB, snapshot_sha256=job["snapshot_sha256"],
                        packet_lock_sha256=digest(bound.packet.lock), command_sha256=digest(encode(description)),
                        workspace_sha256=digest(encode(expected))), "attempt job")
    return ref
