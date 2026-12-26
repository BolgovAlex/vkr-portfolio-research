"""Версия R37, закрепленные входы R38 и общая подготовка штаба"""
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R38 = HQ / "r38"
MANIFEST = R38 / "results/astra/inputs.json"
PIN = "e612d9e5ca8d1c84410cbf0931ac7f9bfaa850e51d46242c6c379f45abe055b7"


def digest(data):
    return sha256(data).hexdigest()


def read(path):
    raw = (ROOT / path).read_bytes()
    expected = PIN if path == MANIFEST else SPEC["sha256"].get(str(path)) or KIT[str(path)]
    if (ROOT / path).is_symlink() or digest(raw) != expected:
        raise ValueError(f"{path} SHA-256")
    return raw


def kit(path):
    return {r["path"]:r["sha256"] for r in csv.DictReader(io.StringIO(read(path).decode()), strict=True)}


SPEC = json.loads(read(MANIFEST))
KIT = kit(Path(SPEC["kit"]))
sys.path.insert(0, str(ROOT))
for module in ("prepare_short.py", "joint.py"):
    read(R38 / module)
from research.hq_reviews.r38 import prepare_short as hq
from research.hq_reviews.r37.results.astra import proof_batch as batch
from research.hq_reviews.r37.results.astra.inputs import encode, require
from research.hq_reviews.r37.results.sol_2 import process_call as process


def short():
    return json.loads(read(R38 / "inputs/short.json"))


def checked(work):
    require(json.loads(read(R38/"inputs.json"))["roles"]["astra"] == SPEC["astra"], "R37 Astra")
    require(len(KIT) == SPEC["kit_files"], "kit size")
    for path in SPEC["sha256"]:
        read(path)
    for pin, name in (line.split() for line in read(R38/"inputs/handoff.sha256").decode().splitlines()):
        if name in SPEC["sha256"]:
            require(SPEC["sha256"][name] == pin, "handoff "+name)
    for path,pin in kit(HQ/"r37/inputs/kit.csv").items():
        if path in SPEC["sha256"] or path in KIT:
            require(SPEC["sha256"].get(path, KIT.get(path)) == pin, "R37 pin "+path)
    # checked сверяет все записи общей описи и не исполняет команды поиска
    return hq.checked(work)
