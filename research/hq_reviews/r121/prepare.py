"""Опубликованные строки R68 и их номера выпусков в R117"""

import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent


def get(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def put(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def select(r, columns):
    return {col: r[col] for col in columns.split()}


def same(a, b):
    if a != b:
        raise ValueError("STOP Несогласованные проекции R68 и R117")


def pair(source, public, ids, reverse):
    for row, projected in zip(source, public, strict=True):
        if "issue" in projected:
            key, label = row["security_id"], projected["issue"]
            same(ids.setdefault(key, label), label)
            same(reverse.setdefault(label, key), key)
        same(
            {k: row[k] for k in projected if k != "issue"},
            {k: v for k, v in projected.items() if k != "issue"},
        )
        yield {**projected, **{k: v for k, v in row.items() if k not in projected and k != "security_id"}}


def split(orders):
    sent, outcomes, transfers = [], [], []
    for r in orders:
        sent.append(select(r, "model signal execution issue held sent limit_cents required_exit"))
        outcomes.append(select(r, "model signal execution issue filled close_cents fee_micro release"))
        n, fee = int(r["filled"]), int(r["fee_micro"])
        gross = abs(n) * int(r["close_cents"]) * 10000 if n else 0
        transfers.append(
            {
                "model": r["model"],
                "date": r["execution"],
                "issue": r["issue"],
                "filled": n,
                "buy_micro": gross + fee if n > 0 else 0,
                "sale_micro": gross - fee if n < 0 else 0,
                "fee_micro": fee,
                "release": r["release"],
            }
        )
    return sent, outcomes, transfers


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=False)
    ids, reverse = {}, {}
    data = {}
    for table, n in [
        ("accounts", 759),
        ("batches", 36),
        ("orders", 431),
        ("lots", 7862),
        ("dividends", 799),
    ]:
        src = get(HQ / "r68/shared" / (table + ".csv"))
        exported = get(HQ / "r117/shared" / ("r68_" + table + ".csv"))
        rows = list(pair(src, exported, ids, reverse))
        same(len(rows), n)
        data[table] = rows
    calendar = [select(d, "model date") for d in data["accounts"]]
    put(folder, "calendar", calendar)
    put(folder, "controls", data["accounts"])
    put(folder, "batches", data["batches"])
    for name, rows in zip(("submitted", "outcomes", "transfers"), split(data["orders"]), strict=True):
        put(folder, name, rows)
    put(folder, "marks", [select(r, "model date issue close_cents") for r in data["lots"]])
    put(folder, "lot_controls", data["lots"])
    dividends = data["dividends"]
    received, earned = {}, {}
    for r in dividends:
        bucket = earned if r["kind"] == "earned" else received
        key = (r["model"], r["issue"], r["origin"])
        if key in bucket:
            raise ValueError("STOP Повтор платежного ключа")
        bucket[key] = r
    for table, events in (("accruals", earned), ("settlements", received)):
        inp = get(HQ / "r120/shared" / (table + ".csv"))
        same(len(inp), len(events))
        for r in inp:
            v = events[r["model"], r["issue"], r["origin"]]
            if table == "accruals":
                same((v["kind"], v["date"], v["prior"]), ("earned", r["origin"], r["prior"]))
            else:
                same((v["kind"], v["date"], v["amount_micro"]), ("paid", r["date"], r["amount_micro"]))
        put(folder, table, inp)
    put(folder, "entries", [select(v, "model issue origin date kind amount_micro") for v in dividends])
    put(folder, "patches", get(HQ / "r120/results/sol_3/output/patches.csv"))
    put(folder, "events_t", [r for r in data["lots"] if r["issue"] == "3" and r["date"] == "2020-10-08"])
    put(folder, "prior_requests", get(HQ / "r120/results/sol_3/search_log.csv"))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
