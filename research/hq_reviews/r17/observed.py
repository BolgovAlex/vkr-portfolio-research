"""Архивные исполнения при фиксированных отметках сигнала, без перехода к следующей дате"""

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
A22 = "research/mop_dynamic_policy/auction_position_a22/output/rows.csv"
BOOK = {"historical_standard": "H", "boosted_standard": "B", "markowitz_standard": "M"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path, digest):
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, path.name)
    return list(csv.DictReader(io.StringIO(data.decode())))


def evaluate():
    pins = json.loads((HERE / "inputs.json").read_bytes())
    original = read(ROOT / A22, pins[A22])
    packets = read(HERE / "packets.csv", "ba85a2dfc7ef3d049f5d2ec78718fc641b7916cc62c3c3f61d939eacf08bb635")
    bounds = read(HERE / "limits.csv", "37e335183f02e5e46b352c666a85312f580550f9cf02a331046a2f797a980a65")
    fills, groups, cases = {}, defaultdict(list), {}
    for r in original:
        if (r["year"], r["timing"], r["bp"]) != ("2020", "lag", "1") or r["book"] not in BOOK:
            continue
        key = BOOK[r["book"]], r["signal"], r["security_id"]
        require(key not in fills, key)
        fills[key] = r
    for r in packets:
        if r["rule"] == "archive":
            groups[r["model"], r["signal"]].append(r)
    for r in bounds:
        if r["rule"] == "archive":
            cases[r["model"], r["signal"], r["scenario"]] = r
    require(len(groups) == 36 and len(fills) == 465 and len(cases) == 216, "покрытие")
    for (model, day), block in sorted(groups.items()):
        start = cases[model, day, "start"]
        endpoint = cases[model, day, "full_mark"]
        edge = cases[model, day, "box_mark"]
        touched = declined = 0
        assets = {}
        turnover = F(0)
        for r in block:
            key = model, day, r["security_id"]
            qty, h, p = int(r["sent"]), int(r["held"]), F(r["mark"])
            require(key not in assets, "выпуск повторен")
            filled = 0
            if qty:
                a = fills.pop(key)
                require(qty == int(a["signed_order"]) and h == int(a["archive_units_at_signal"]), key)
                filled = int(a["archived_fill"])
                require(filled in (0, qty), "неожиданное исполнение")
                touched += 1
                declined += filled == 0
            turnover += abs(filled) * p
            assets[key] = (h + filled) * p
        value = F(start["nav_usd"]) - F(3, 10000) * turnover
        slacks = F(4, 5) * value - sum(assets.values()), value / 10 - max(assets.values())
        fields = ("risky_slack_usd", "name_slack_usd")
        for value, name in zip(slacks, fields):
            require(value >= F(edge[name]) and F(endpoint[name]) >= 0, name)
            if not declined:
                require(value == F(endpoint[name]), "совпадение полного исполнения")
        yield dict(
            model=model,
            signal=day,
            submitted=touched,
            unfilled=declined,
            start_total_ok=int(F(start[fields[0]]) >= 0),
            start_name_ok=int(F(start[fields[1]]) >= 0),
            total_slack_usd_exact=str(slacks[0]),
            name_slack_usd_exact=str(slacks[1]),
            total_ok=int(slacks[0] >= 0),
            name_ok=int(slacks[1] >= 0),
        )
    require(not fills, "лишние исполнения")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    rows = list(evaluate())
    stream = io.StringIO()
    table = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    table.writeheader()
    table.writerows(rows)
    file = HERE / "observed.csv"
    data = stream.getvalue().encode()
    if args.write:
        file.write_bytes(data)
    require(file.read_bytes() == data, file.name)
    print(file.name, len(rows), hashlib.sha256(data).hexdigest())
