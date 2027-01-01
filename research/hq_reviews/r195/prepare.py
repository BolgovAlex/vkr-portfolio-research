"""Выделить только видимые на закрытии остатки R185 и сверить денежные статьи"""

import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r195 import feed as f


def build():
    reports = f.account.read(f.ROOT / f.INPUTS[1])
    with (f.ROOT / f.INPUTS[2]).open(encoding="utf-8", newline="") as src:
        closes = [r for r in csv.DictReader(src, strict=True) if r["phase"] == "close"]
    keyed = {r["model"] + "/" + r["sale_mode"]: r for r in closes}
    f.require(len(closes) == len(keyed) == 9, "закрытия")
    states = {}
    for path, r in keyed.items():
        model, mode = path.split("/")
        row = reports[model][mode]
        result = row["result"]
        book = result["book"]
        f.require(book["schema"] == "TEST-184", "версия")
        next_bar = row["reply"]["data"]["next"]
        f.account.check_bar(next_bar, book["step"])
        s = f.validate(
            dict(
                step=book["step"],
                cash=book["cash"],
                old=book["old"],
                claims=book["claims"],
                nav=result["nav"],
                active=next_bar["active"],
                marks=next_bar["marks"],
            )
        )
        equity = sum(s["marks"][k] * q * f.CENT for k, q in s["old"].items())
        observed = (s["nav"], s["cash"], sum(s["claims"].values()), equity, 0)
        expected = tuple(
            int(r[k]) for k in ("nav", "cash", "claims", "equity", "reserve")
        )
        f.require(
            observed == expected
            and result["residual"] == 0
            and s["cash"] == int(r["free"]),
            path,
        )
        states[path] = s
    return (
        json.dumps(states, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    ).encode()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    output = build()
    if args.write:
        with f.FILE.open("xb") as file:
            file.write(output)
    f.require(output == f.FILE.read_bytes(), "видимый срез")
    print("calendar TEST", len(f.accounts()), "closed accounts")
