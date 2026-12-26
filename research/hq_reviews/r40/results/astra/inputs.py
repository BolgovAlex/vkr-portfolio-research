"""Только описи, прогнозы и снимки, закрепленные для Astra"""
import csv
from fractions import Fraction as Q
from hashlib import sha256
from importlib import import_module
import io
import json
from pathlib import Path
import struct
import sys

HQ = Path("research/hq_reviews")
R38, R39, R40 = (HQ / name for name in ("r38", "r39", "r40"))
PIN = "2206fb9e6a45164f4d8b9a58a890621c72e4c4dbce3f566a8791f7956d1be0eb"
SIGNAL = "2020-02-28"
MODES = ("separate", "once")
METHODS = {"H": "history", "B": "boosted_market"}


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def digest(raw):
    return sha256(raw).hexdigest()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode()), strict=True))


def unique(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[k] for k in fields)
        require(key not in result and all(key), f"key {key}")
        result[key] = row
    return result


class Snapshot:
    def __init__(self, root):
        raw = (root/R40/"results/astra/inputs.json").read_bytes()
        require(digest(raw) == PIN, "inputs.json")
        self.spec = json.loads(raw)
        self.data = {}
        for name, pin in self.spec["sha256"].items():
            file = root/name
            require(not file.is_symlink() and file.is_file(), name)
            raw = file.read_bytes()
            require(digest(raw) == pin, name + " SHA-256")
            self.data[Path(name)] = raw

        require(json.loads(self.read(R40/"inputs.json"))["roles"]["astra"] == self.spec["astra"],
                "R39 Astra")
        handoff = {n: v for v, n in (line.split() for line in
                                     self.read(R40/"inputs/handoff.sha256").decode().splitlines())}
        kit, previous = ({r["path"]: r["sha256"] for r in rows(self.read(d/"inputs/kit.csv"))}
                         for d in (R40, R39))
        nested = json.loads(self.read(R38/"results/astra/inputs.json"))["sha256"]
        for name, pin in self.spec["sha256"].items():
            if Path(name).is_relative_to(R40):
                require(handoff.get(name, pin) == pin, "R40 handoff")
            else:
                require(kit.get(name, nested.get(name)) == pin and previous.get(name, pin) == pin,
                        name + " inventory")

        # Интерфейс Catalog.forecast для одного сигнала без загрузки остальных пакетов
        self.window, = self.csv(HQ/"r25/inputs/windows.csv")
        self.calendar = {SIGNAL: self.window["execution"]}
        self.fixed = {}

    def read(self, path, expected=None):
        raw = self.data[path]
        require(expected is None or expected == digest(raw), f"matrix file {path}")
        return raw

    def csv(self, path):
        return [r for r in rows(self.read(path)) if r["signal"] == SIGNAL]


def validate_matrix(ids, raw, rebuilt, reference):
    table = csv.reader(io.StringIO(raw.decode()), strict=True)
    require(next(table) == ids, "matrix columns")
    matrix = [[float(v) for v in row] for row in table]
    require(matrix == rebuilt["rows"], "R25 returns or scale")
    binary = struct.pack("<960d", *(v for row in matrix for v in row))
    require(digest(binary) == rebuilt["sha256"] == reference, "R39 binary64 matrix")
    return tuple(tuple(Q(x) for x in row) for row in matrix)


def forecasts(root, source):
    # Ровно те функции подготовки и интерполяции, которые использовал путь R39
    sys.path[:0] = [str(root/HQ/p/"results/astra") for p in ("r26", "r22")]
    try:
        intake = import_module("intake")
        matrices = import_module("scenarios").matrices
    finally:
        del sys.path[:2]

    ref = unique(source.csv(R39/"results/astra/output/matrices.csv"), "model", "interpolation")
    require(len(ref) == 4, "R39 coverage")
    result, checks = {}, []
    window = source.window
    for model, method in METHODS.items():
        packet = intake.Catalog.forecast(source, model, SIGNAL)
        raw = packet.files["forecast.json"]
        doc = json.loads(raw)
        ids = doc["ids"]
        rebuilt = matrices((model, SIGNAL), doc)
        for mode in MODES:
            r = ref[model, mode]
            require(r["method"] == method and r["restoration"] == "PASS"
                    and r["weight"] == doc["weight"] == "1/60" and r["active"] == "16"
                    and r["scenarios"] == "60" and r["units"] == "SIMPLE_RETURN_FRACTION"
                    and r["horizon"] == "MONTHLY" and r["window_start"] == window["execution"]
                    and r["window_end"] == window["end"] and r["sessions"] == window["sessions"]
                    and digest(raw) == r["forecast_sha256"] and digest(intake.encode(ids)) == r["order_sha256"],
                    f"R39 forecast {model} {mode}")
            pin = r["matrix_sha256"]
            matrix = validate_matrix(ids, packet.matrices[mode], rebuilt[mode], pin)
            result[mode, model] = (tuple(ids), matrix)
            checks.append(dict(interpolation=mode, forecast=model, active=len(ids),
                               scenarios=len(matrix), weight=r["weight"], matrix_sha256=pin,
                               r25_elementwise="PASS", r39_binary64="PASS"))
    return result, checks
