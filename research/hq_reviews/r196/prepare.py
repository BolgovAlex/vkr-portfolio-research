"""Отбираем из опубликованной границы только план без взноса при уступке 10 б.п."""

import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r196 import feed as f


def build():
    accounts = f.previous.accounts()
    controls = {}
    with (f.ROOT / f.INPUTS[-1]).open(encoding="utf-8", newline="") as src:
        for row in csv.DictReader(src, strict=True):
            key, band = row["key"].rsplit("/", 1)
            if int(band) != f.BAND or int(row["deposit"]):
                continue
            path, rule = key.rsplit("/", 1)
            f.require(key not in controls and path in accounts, key)
            pairs = [part.split("=") for part in row["sells"].split()]
            sold = {k: int(q) for k, q in pairs}
            f.require(len(sold) == len(pairs), key)
            p = f.evaluate(accounts[path], rule, 0, sold)
            f.require(
                p["ok"]
                and p["turnover"] == int(row["turnover"])
                and p["loss"] == int(row["slippage"]) + int(row["fee"]),
                key,
            )
            controls[key] = sold
    f.require(len(controls) == 18, "число исходных планов")
    return (json.dumps(controls, indent=2, sort_keys=True) + "\n").encode()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    output = build()
    if args.write:
        with f.FILE.open("xb") as file:
            file.write(output)
    f.require(output == f.FILE.read_bytes(), "планы без запаса")
    print("calendar TEST", len(list(f.cases())), "cases")
