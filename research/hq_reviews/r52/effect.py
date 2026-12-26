"""Вклад суммы и состава акций в результат второго решения R51."""
import csv
import hashlib
from fractions import Fraction as F
from pathlib import Path
import sys

HQ = Path(__file__).resolve().parents[1]
SCOPE = "PREFIX_R25_R33"
POSITIONS = "1817f24c0c9fa89d828f54aebc80c33e3354bf9b446f0f51d11d0cf1122aca18"
PANEL = "9eda24187ea47abe335d875684f76ca6b252456a9208d45db5b471d206d715d0"
EVENTS = "64506bd0e9a308ca471213765ad7f2025968bfc06287eec54813cfe5372340fb"


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def read(file, digest):
    data = (HQ / file).read_bytes()
    require(hashlib.sha256(data).hexdigest() == digest, file)
    return list(csv.DictReader(data.decode().splitlines()))


def save(name, table):
    with name.open("x", encoding="utf-8", newline="") as out:
        w = csv.DictWriter(out, fieldnames=table[0], lineterminator="\n")
        w.writeheader()
        w.writerows(table)


def account(model, positions, panel, rights):
    book = [p for p in positions if p["model"] == model]
    require(len(book) == len({p["security_id"] for p in book}) == 22, model)
    events = {}
    for r in rights:
        if r["model"] == model and r["entry"] == "NEW_IN_WINDOW":
            key = r["security_id"], r["origin"]
            require("2020-02-03" < key[1] <= "2020-02-28" and key not in events, key)
            events[key] = F(r["per_share_usd"]) * 1000000
    nav = {r["date"]: int(r["nav_micro"]) for r in panel if r["model"] == model}
    before = nav["2020-02-03"] + sum(int(p["fee_micro"]) for p in book)
    rows = {}
    for kind in ("OLD", "EXIT", "FULL"):
        exposure = result = fees = 0
        for p in book:
            trade = kind == "FULL" or (kind == "EXIT" and p["active"] == "0")
            n = int(p["after"] if trade else p["before"])
            if trade:
                fees += int(p["fee_micro"])
            start = int(p["close_0203_cents"]) * 10000
            end = int(p["close_0228_cents"]) * 10000
            new = sum(x for (s, day), x in events.items() if s == p["security_id"])
            exposure += n * start
            result += n * (end - start + new)
        require(exposure > 0 and result == int(result), model, kind)
        rows[kind] = dict(model=model, variant=kind, before_micro=before,
                          equity_micro=exposure, gain_micro=int(result),
                          rate=F(result, exposure), fee_micro=fees,
                          end_micro=before + int(result) - fees, scope=SCOPE)
    require(rows["FULL"]["end_micro"] == nav["2020-02-28"], model, "end")
    return rows, events


def effects(rows):
    a, b = rows["EXIT"], rows["FULL"]
    e0, e1 = a["equity_micro"], b["equity_micro"]
    r0, r1 = a["rate"], b["rate"]
    return dict(exit=F(a["end_micro"] - rows["OLD"]["end_micro"]),
                size_first=(e1 - e0) * r0, size_last=(e1 - e0) * r1,
                mix_first=e0 * (r1 - r0), mix_last=e1 * (r1 - r0),
                fee_effect=F(a["fee_micro"] - b["fee_micro"]),
                active=F(b["end_micro"] - a["end_micro"]),
                total=F(b["end_micro"] - rows["OLD"]["end_micro"]))


def sign(x):
    return (x > 0) - (x < 0)


def record(label, d):
    out = dict(target=label)
    for k in ("size", "mix"):
        a, b = d[k + "_first"], d[k + "_last"]
        out[k + "_sign"] = sign(a) if sign(a) == sign(b) else "ORDER_DEPENDENT"
        out[k + "_average_usd"] = (a + b) / 2000000
    require(d["size_first"] + d["mix_last"] == d["size_last"] + d["mix_first"]
            == d["active"] - d["fee_effect"] and d["exit"] + d["active"] == d["total"],
            label, "reconciliation")
    return dict(**out, **{k + "_usd": v / 1000000 for k, v in d.items()}, scope=SCOPE)


def run(folder):
    positions = read("r51/inputs/positions.csv", POSITIONS)
    panel = read("r50/inputs/panel.csv", PANEL)
    rights = read("r33/results/terra_b/output/rights.csv", EVENTS)
    books, changes, events = [], {}, []
    for model in "HBM":
        rows, keys = account(model, positions, panel, rights)
        books.extend(rows.values())
        events.append(keys)
        changes[model] = effects(rows)
    require(events[0] == events[1] == events[2] and len(events[0]) == 7, "common rights")
    for pair in ("B-H", "H-M", "B-M"):
        x, y = pair.split("-")
        changes[pair] = {k: v - changes[y][k] for k, v in changes[x].items()}
    output = [record(name, delta) for name, delta in changes.items()]
    folder.mkdir()
    save(folder / "allocations.csv", books)
    save(folder / "decomposition.csv", output)
    print("MATCH 9 levels, 7 new rights, both orders for 3 portfolios and 3 differences")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
