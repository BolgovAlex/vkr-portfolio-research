"""Запас финансирования на неизменных пакетах R21 по определению R47"""
import csv
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
A, B = "2019-12-31", "2020-01-31"
MODELS = "HBM"
START = F(100_000)
BUY = F(10003, 10000)
SCOPE = "ARCHIVE_R21"


def check(ok, *message):
    if not ok:
        raise ValueError(message)


def keyed(rows, *cols):
    table = {tuple(r[k] for k in cols): r for r in rows}
    check(len(table) == len(rows), "duplicate", cols)
    return table


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def dollars(x):
    micros = F(x)*1_000_000
    check(micros.denominator == 1, "money precision", x)
    return format((Decimal(int(micros))/1_000_000).normalize(), "f")


def inputs():
    hashes = {r["path"]: r["sha256"] for r in read(HQ/"r47/inputs/kit.csv")}

    def pinned(name):
        p = HQ/name
        check(hashes[p.relative_to(ROOT).as_posix()] == sha256(p.read_bytes()).hexdigest(), name)
        return read(p)

    keys = ("model", "signal", "execution", "security_id")
    orders = keyed(pinned("r20/prefix/archive_orders.csv"), *keys)
    fills = keyed(pinned("r21/results/terra_a/fills.csv"), *keys)
    check(orders.keys() == fills.keys() and len(orders) == 67, "orders")
    first = {}
    second = dict.fromkeys(MODELS, F(0))
    for k, row in orders.items():
        m, s, _, sid = k
        q = int(row["signed_order"])
        check(s in (A, B) and q == int(fills[k]["archived_fill"]), k)
        if q <= 0:
            check(s == B and q < 0, k, "unexpected early proceeds")
            continue
        posted = q*F(row["order_limit_usd"])*BUY
        actual = q*F(fills[k]["fill_price_usd"])*BUY
        check(0 < actual <= posted, k, "price")
        if s == A:
            first[m, sid] = actual, posted
        else:
            second[m] += posted
    check(len(first) == 30, "first buys")
    payments = {}
    for r in pinned("r21/all_events.csv"):
        if r["type"] == "dividend_payment":
            key = r["security_id"], r["origin"], r["date"]
            by_book = payments.setdefault(key, {})
            m = r["model"]
            check(m not in by_book, key, m)
            by_book[m] = F(r["amount_usd"])
    check(len(payments) == 3 and all(set(t) == set(MODELS) for t in payments.values()), "payments")
    return first, second, payments


def ceiling(reserve1, base, extra, reserve2, paid):
    """Наибольший допустимый множитель, включая точное касание"""
    room = START+paid-base-reserve2
    if START < reserve1 or room < 0:
        return None
    return min(F(1), room/extra) if extra else F(1)


def costs(first, m):
    return tuple(sum(values[i] for (book, _), values in first.items() if book == m)
                 for i in (0, 1))


def first_packet(first, second, payments):
    result = []
    for mode in ("PLAN", "DELAY_ALL"):
        extrema = {}
        for m in MODELS:
            base, reserve1 = costs(first, m)
            gap = reserve1-base
            reserve2 = second[m]
            paid = (sum(x[m] for (_, _, day), x in payments.items() if day <= B)
                    if mode == "PLAN" else F(0))
            room = START+paid-base-reserve2
            limit = ceiling(reserve1, base, gap, reserve2, paid)
            if limit is not None:
                check(max(reserve1, base+limit*gap+reserve2-paid) <= START, m)
                if limit < 1:
                    check(base+limit*gap+reserve2-paid == START, m, "binding")
            extrema[m] = limit
            result.append(dict(model=m, payout=mode, reserve1_usd=dollars(reserve1),
                               debit1_usd=dollars(base), room_to_limit_usd=dollars(gap),
                               reserve2_usd=dollars(reserve2), paid_usd=dollars(paid),
                               minimum_archive_usd=dollars(max(reserve1, base+reserve2-paid)),
                               minimum_limit_usd=dollars(max(reserve1, reserve1+reserve2-paid)),
                               free_at_archive_usd=dollars(room), free_at_limit_usd=dollars(room-gap),
                               headroom_bp=str(10_000*room/base),
                               coefficient_max=str(limit) if limit is not None else "EMPTY",
                               scope=SCOPE))
        common = min(extrema.values()) if None not in extrema.values() else None
        for r in result[-len(MODELS):]:
            r["common_max"] = str(common) if common is not None else "EMPTY"
            r["binding_books"] = "|".join(m for m in MODELS if extrema[m] == common)
    return result


if __name__ == "__main__":
    write(Path(sys.argv[1]), first_packet(*inputs()))
