"""Входы R93. Меняем только прогноз первых двух дат старта, не вычисляем портфели"""

import csv
import json
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
BASE = HQ / "r92/shared"
FIRST = {"history": 16, "boosted_market": 4}
YEARS = ("2019", "2021")


def need(ok, key):
    if not ok:
        raise ValueError(key)


def load():
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        expected, name = line.split("  ", 1)
        need(sha256((ROOT / name).read_bytes()).hexdigest() == expected, name)
    sys.path[:0] = [str(HERE), str(HQ / "r66/results/astra")]
    try:
        import kit
        from kelly.scenarios import matrices
    finally:
        del sys.path[:2]
    return kit, matrices


def canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def forecast(position):
    return [[-0.0989, 0.0011, 0.1011] if i == position else [-0.06, -0.05, -0.04] for i in range(1, 17)]


def transform(year, kit, matrices, previous, bindings, proof):
    source = json.loads((BASE / f"control_{year}.json").read_bytes())
    need(source["year"] == year and source["label"] == "SYNTHETIC", year)
    data = deepcopy(source)
    defaults = data["template"].pop("forecasts")
    need(set(defaults) == FIRST.keys() and len(data["signals"]) == 12, year)
    for n, (signal, month) in enumerate(sorted(data["signals"].items()), 1):
        need("forecasts" not in month and "targets" not in month, signal)
        month["forecasts"] = (
            {method: forecast(i) for method, i in FIRST.items()} if n == 1 else deepcopy(defaults)
        )
        for model in "HBM":
            key = f"{year}/{signal}/{model}"
            old = kit._format.snapshot(year, model, signal, source["signals"][signal], source["template"])
            snap = kit.snapshot(year, model, signal, month, data["template"])
            need(kit.digest(old) == previous[key]["snapshot_sha256"], key)
            need(dict(snap, forecast=old["forecast"]) == old, key)
            check = matrices(("H" if model == "M" else model, signal), snap["forecast"])
            hashes = {k: v["sha256"] for k, v in check.items()}
            same = canonical(snap) == canonical(old)
            unchanged = [hashes[k] == previous[key]["matrix_sha256"][k] for k in ("separate", "once")]
            need([same, *unchanged] == [n > 1] * 3, key)
            bindings[key] = dict(snapshot_sha256=kit.digest(snap), matrix_sha256=hashes)
            proof.append(
                dict(
                    year=year,
                    signal=signal,
                    ordinal=n,
                    model=model,
                    same_snapshot=int(same),
                    same_separate=int(unchanged[0]),
                    same_once=int(unchanged[1]),
                )
            )
        need(
            bindings[f"{year}/{signal}/H"]["matrix_sha256"]
            == bindings[f"{year}/{signal}/M"]["matrix_sha256"],
            signal,
        )
    return data


def prepare(out):
    kit, matrices = load()
    previous = json.loads((BASE / "bindings.json").read_bytes())
    bindings, proof = {}, []
    new = {f"control_{y}": transform(y, kit, matrices, previous, bindings, proof) for y in YEARS}
    need(len(bindings) == len(proof) == 72 and bindings.keys() == previous.keys(), "сетка R93")
    new["bindings"] = bindings
    out.mkdir()
    for name, obj in new.items():
        (out / (name + ".json")).write_bytes(canonical(obj) + b"\n")
    with (out / "identity.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(proof[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(proof)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
