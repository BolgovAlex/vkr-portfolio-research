"""Опись, общая подготовка R38 и проверка единиц и горизонта двух прогнозов"""
import csv
from datetime import date
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[5]
HQ = Path("research/hq_reviews")
R39 = HQ / "r39"
MANIFEST = R39 / "results/astra/inputs.json"
PIN = "712628ddd6c6edf77664c7942efc8bdf39888ed8aec251372e9031684d19caa1"
SIGNAL = "2020-02-28"
METHODS = {"H":"history", "B":"boosted_market"}
MODES = ("separate", "once")


def digest(raw):
    return sha256(raw).hexdigest()


def read(path):
    raw = (ROOT/path).read_bytes()
    if (ROOT/path).is_symlink() or digest(raw) != (PIN if path == MANIFEST else SPEC["sha256"][str(path)]):
        raise ValueError(f"{path} SHA-256")
    return raw


SPEC = json.loads(read(MANIFEST))
for path in SPEC["sha256"]:
    read(path)
sys.path.insert(0, str(ROOT))
from research.hq_reviews.r38.results.astra import inputs as prior, proof
from research.hq_reviews.r38.results.astra.inputs import require
from research.hq_reviews.r39.results.astra.compare import Forecast, Q


def checked(work):
    require(json.loads(read(R39/"inputs.json"))["roles"]["astra"] == SPEC["astra"], "R38 version")
    kit = {r["path"]:r["sha256"] for r in csv.DictReader(io.StringIO(read(R39/"inputs/kit.csv").decode()))}
    pins = {**prior.KIT, **prior.SPEC["sha256"], **SPEC["sha256"]}
    for name,pin in pins.items():
        if name in kit:
            require(kit[name] == pin, "kit "+name)
    for pin,name in (r.split() for r in read(R39/"inputs/handoff.sha256").decode().splitlines()):
        if name in pins:
            require(pins[name] == pin, "handoff "+name)
    # Стандартная проверка общей описи и сборка R38, без команд поиска
    calls = prior.checked(work)
    return {model:calls[model] for model in METHODS}


def month(value):
    dt = date.fromisoformat(value)
    return 12*dt.year+dt.month


def horizon(slot, forecast):
    require(slot["signal"] == forecast["signal"] == SIGNAL
            and month(slot["execution"]) == month(slot["end"]) == month(SIGNAL)+1
            and slot["execution"] < slot["end"] and int(slot["sessions"]) > 0, "decision window")
    spans = sorted(forecast["intervals"])
    require(len(spans) == 60 and len({d for d,_,_ in spans}) == 60 and
            all(d < start < end < SIGNAL and month(d)+1 == month(start) == month(end)-1
                for d,start,end in spans)
            and all(a[2] == b[1] for a,b in zip(spans, spans[1:]))
            and spans[-1][2] == forecast["last_train_exit"], "monthly forecast intervals")
    return slot["execution"], slot["end"], slot["sessions"]


def values(ids, raw, rebuilt, pin):
    rows = csv.reader(io.StringIO(raw.decode()), strict=True)
    require(next(rows) == ids, "matrix columns")
    matrix = tuple(tuple(float(x) for x in row) for row in rows)
    require(len(matrix) == 60 and all(len(row) == len(ids) for row in matrix)
            and all(math.isfinite(x) and x >= -1 for row in matrix for x in row), "simple returns")
    # Масштаб подтверждаем поэлементной сверкой с восстановлением из квантилей в долях
    require(matrix == tuple(map(tuple,rebuilt["rows"])), "matrix scale or content")
    data = struct.pack("<"+str(len(ids)*60)+"d", *(x for row in matrix for x in row))
    require(digest(data) == rebuilt["sha256"] == pin, "binary64 matrix")
    return tuple(tuple(Q(x) for x in row) for row in matrix)


def forecasts(call):
    ref = proof.binding(call)
    model = ref["model"]
    slot = call.slot
    packet = call.bound.packet
    f = json.loads(packet.files["forecast.json"])
    lock = json.loads(packet.lock)
    ids = f["ids"]
    require(slot["method"] == METHODS[model] and list(f["forecasts"]) == [slot["method"]]
            and ids == lock["ids"] and len(ids) == len(set(ids)) == ref["active"], "active order")
    require(Q(f["weight"]) == Q(1,60), "probability")
    period = horizon(slot, f)
    worker = Path(__file__).with_name("restore.py")
    raw = subprocess.check_output([sys.executable, "-I", "-S", "-B", str(worker)], cwd=call.directory)
    restored = json.loads(raw)
    require((restored["model"],restored["signal"]) == (model,SIGNAL) and restored["ids"] == ids
            and restored["hashes"] == lock["hashes"], "restored input")
    result, metadata = {}, []
    for mode in MODES:
        pin = ref["matrices"][mode]
        matrix = values(ids, packet.matrices[mode], restored["matrices"][mode], pin)
        result[mode] = Forecast(tuple(ids), matrix, Q(f["weight"]), period)
        metadata.append(dict(signal=SIGNAL, model=model, method=slot["method"], interpolation=mode,
                             active=len(ids), scenarios=len(matrix), weight=f["weight"], units="SIMPLE_RETURN_FRACTION",
                             horizon="MONTHLY", window_start=period[0], window_end=period[1], sessions=period[2],
                             packet_lock_sha256=ref["packet_lock_sha256"], forecast_sha256=slot["forecast_sha256"],
                             order_sha256=digest(prior.encode(ids)), matrix_sha256=pin, restoration="PASS"))
    return result, metadata
