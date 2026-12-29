"""Меняет только цены двух искусственных примеров, без операций с портфелем"""

import csv
import json
import sys
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kit

sys.path.pop(0)
ROOT = HERE.parents[2]
BASE = HERE.parent / "r84" / "shared"
YEARS = ("2019", "2021")
NAMES = {f"CUSIP.ZZ{i:07d}": i for i in range(1, 18)}


def need(ok, key):
    if not ok:
        raise ValueError(key)


def quote(code, t):
    i = NAMES[code]
    u = (t + 7 * i) % 40
    return 900 + 11 * i + (i % 3 - 1) * (t // 8) + min(u, 40 - u)


def reprice(original, days, pins, bindings):
    data = deepcopy(original)
    year = data["year"]
    need(year in YEARS and data["label"] == "SYNTHETIC", year)
    need(len(days) == len(set(days)) == 253 and days[1:] == sorted(data["sessions"]), year)
    need(len(data["signals"]) == 12 and min(data["signals"]) == days[0], year)
    index = {date: t for t, date in enumerate(days)}
    for group, field in (("sessions", "prices_cents"), ("signals", "marks_cents")):
        for day, obs in data[group].items():
            before = obs[field]
            need(before and set(before) <= NAMES.keys() and set(before.values()) == {1000}, day)
            obs[field] = {code: quote(code, index[day]) for code in before}
    for day, month in data["signals"].items():
        old = original["signals"][day]
        need("targets" not in month and set(month["active"]) <= month["marks_cents"].keys(), day)
        if day != days[0]:
            prices = data["sessions"][day]["prices_cents"]
            marks = month["marks_cents"]
            need(all(marks[k] == prices[k] for k in prices.keys() & marks.keys()), day)
        for model in kit.METHOD:
            key = f"{year}/{day}/{model}"
            source = kit.snapshot(year, model, day, old, data["template"])
            snap = kit.snapshot(year, model, day, month, data["template"])
            need(kit.digest(source) == pins[key]["snapshot_sha256"], key)
            need(dict(snap, marks_cents=source["marks_cents"]) == source and snap != source, key)
            bindings[key] = dict(pins[key], snapshot_sha256=kit.digest(snap))
    return data


def prepare(out):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        need(sha256((ROOT / name).read_bytes()).hexdigest() == digest, name)
    with (HERE.parent / "r82/shared/calendar.csv").open(newline="") as src:
        grid = list(csv.DictReader(src))
    pins = json.loads((BASE / "bindings.json").read_bytes())
    bindings, files = {}, {}
    for year in YEARS:
        days = [row["date"] for row in grid if row["year"] == year and row["trading"] == "1"]
        name = f"control_{year}.json"
        data = json.loads((BASE / name).read_bytes())
        need(data["year"] == year, year)
        files[name] = reprice(data, days, pins, bindings)
    need(len(bindings) == 72 and pins.keys() == bindings.keys(), "привязки")
    files["bindings.json"] = bindings
    out.mkdir()
    for name, obj in files.items():
        raw = json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
        (out / name).write_bytes(raw.encode("ascii"))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
