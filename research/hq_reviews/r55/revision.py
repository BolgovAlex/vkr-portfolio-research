"""Вклад зазора до лимита, последнего цента и комиссии в разность оценок R54."""
import csv
from pathlib import Path
import sys

INPUT = Path(__file__).resolve().parents[1] / "r54" / "inputs"
SCOPE = "SYNTHETIC_ONLY"


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def read(name, *fields):
    rows = {}
    with (INPUT / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for x in csv.DictReader(src):
            key = tuple(x[k] for k in fields)
            require(key not in rows and x["scope"] == SCOPE, name, key)
            rows[key] = x
    return rows


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as dst:
        table = csv.DictWriter(dst, list(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def run(folder):
    prices = read("versions", "security_id", "version")
    packets = read("packets", "model", "security_id")
    require(len(prices) == 38 and len(packets) == 59, "inputs")
    result, totals = [], []
    for (m, k), row in sorted(packets.items()):
        q = int(row["change"])
        if not q:
            continue
        p0, p1 = (int(prices[k, v]["cents"]) for v in ("1", "2"))
        limit = int(row["limit_cents"])
        t = int(prices[k, "2"]["available_tick"])
        require(q * (limit - p0) >= 0 and q * (p1 - limit) == abs(q), m, k)
        fee = 3 * abs(q) * p0
        gap = -10000 * abs(q) * abs(limit - p0)
        cent = -10000 * abs(q)
        change = -10000 * q * (p1 - p0) + fee
        require(change == gap + cent + fee, m, k)
        result.append(dict(model=m, security_id=k, side="BUY" if q > 0 else "SELL",
                           tick=t, shares=abs(q), start_cents=p0, limit_cents=limit, end_cents=p1,
                           gap_micro=gap, cent_micro=cent, fee_micro=fee,
                           delta_micro=change, scope=SCOPE))
    require(len(result) == 41, "orders")
    for m in "HBM":
        for side in ("BUY", "SELL", "ALL"):
            selected = [r for r in result if r["model"] == m and side in (r["side"], "ALL")]
            sums = {field: sum(r[field] for r in selected)
                    for field in ("shares", "gap_micro", "cent_micro", "fee_micro", "delta_micro")}
            totals.append(dict(model=m, side=side, changes=len(selected), **sums, scope=SCOPE))
    folder.mkdir()
    write(folder, "revisions", result)
    write(folder, "effects", totals)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
