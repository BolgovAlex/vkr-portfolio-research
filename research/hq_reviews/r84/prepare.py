"""Штаб строит два учебных входа без исходных целей и закрепляет срезы по датам"""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
HQ = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HQ / "r66/results/astra"))
from kit import snapshot, digest
from kelly.scenarios import matrices


SOURCES = {
    "2019": "79d1653cdf8977c1683fb267effc7e7ef282d1872c793f8ae0b2565fb6ad2504",
    "2021": "7afcb1494147a65c8484ce0c623f0c8a7554e894394db0080d0cea9d7181f78c",
}
HIGH = {"history": (1, 2, 3, 16), "boosted_market": (2, 3, 4, 5)}


def need(ok, key):
    if not ok:
        raise ValueError(key)


def control(year, slots, grid, pins):
    raw = (HQ / f"r82/shared/synthetic_{year}.json").read_bytes()
    need(sha256(raw).hexdigest() == SOURCES[year], year)
    data = json.loads(raw)
    need(data["label"] == "SYNTHETIC" and data["year"] == year, year)
    template = data["template"]
    del template["ids"], template["signal"]
    template["forecasts"] = {
        method: [[0.04, 0.05, 0.06] if i in positive else [-0.06, -0.05, -0.04]
                 for i in range(1, 17)] for method, positive in HIGH.items()
    }
    days = [r["date"] for r in grid if r["year"] == year and r["trading"] == "1"]
    windows = {r["signal"]: r for r in slots if r["year"] == year}
    need(len(days) == 253 and days[1:] == sorted(data["sessions"]), year)
    need(len(windows) == 12 and windows.keys() == data["signals"].keys(), year)
    ids = {f"CUSIP.ZZ{i:07d}" for i in range(1, 18)}
    for day, obs in data["sessions"].items():
        w = windows[obs["signal"]]
        need(w["next_session"] <= day <= w["end"], day)
        need(set(obs["ids"]) <= ids and set(obs["prices_cents"]) <= ids, day)
        need(set(obs["prices_cents"].values()) == {1000}, day)
        need(all(e["date"] == day and e["security_id"] in obs["ids"] for e in obs["events"]), day)
    for s, m in data["signals"].items():
        del m["targets"]
        need(all(m[k] == windows[s][k] for k in ("end", "next_session")), s)
        need(set(m["active"]) <= set(m["marks_cents"]) <= ids, s)
        need(set(m["marks_cents"].values()) == {1000}, s)
        for model in "HBM":
            snap = snapshot(year, model, s, m, template)
            pair = matrices(("H" if model == "M" else model, s), snap["forecast"])
            pins[f"{year}/{s}/{model}"] = dict(
                snapshot_sha256=digest(snap), matrix_sha256={k: v["sha256"] for k, v in pair.items()})
    return data


def main(out):
    def load(name):
        with (HQ / f"r82/shared/{name}.csv").open(newline="") as src:
            return list(csv.DictReader(src))

    slots, grid = load("schedule"), load("calendar")
    pins = {}
    files = {f"control_{y}": control(y, slots, grid, pins) for y in SOURCES}
    need(len(pins) == 72, "число срезов")
    files["bindings"] = pins
    out.mkdir()
    for name, value in files.items():
        raw = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
        need('"targets"' not in raw, name)
        (out / f"{name}.json").write_bytes(raw.encode("ascii"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
