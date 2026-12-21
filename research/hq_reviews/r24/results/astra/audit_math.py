"""Независимые границы через средние предельные расходы на двух блоках акций"""
from collections import defaultdict
import csv
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys

KIT = "0306f01a57011bef0c5111a5a321121431305c6810d5bae391127f30a6188d2a"
DATES = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
PAIRS = ("B-H", "H-M", "B-M")
RADII = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")


def check(ok, *key):
    if not ok:
        raise ValueError(" ".join(map(str, key)))


def table(path, *keys):
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        header = reader.fieldnames or []
        check(len(header) == len(set(header)) and set(keys) <= set(header), path.name, "header")
        result = {}
        for row in reader:
            k = tuple(row[name] for name in keys)
            check(k not in result and None not in row and None not in row.values(), path.name, k)
            result[k] = row
        return result


def two_blocks(qx, qy, nx, ny, low, high, free):
    # Удельные затраты с множителем 10000 не убывают между low и high
    # Средние на общем префиксе и продолжении имеют три крайние пары
    first = min(qx, qy)*(F(1, ny)-F(1, nx))
    tail = F(qy-qx, ny if qy >= qx else nx)
    vertices = [low*(first+tail), low*first+high*tail, high*(first+tail)]
    if free:
        # При фиксированных средних достаточно концов по длине каждого блока
        vertices.extend((F(0), low*first, high*first))
    return min(vertices), max(vertices)


def portfolio(base, pools, pair, radius, mode):
    x, y = pair.split("-")
    nx, ax = base[x]
    ny, ay = base[y]
    constant = 10000*(ax/nx-ay/ny)
    lo = hi = separate_lo = separate_hi = archived = constant
    free = mode == "FREE_CAP"
    for close, limit, d, qty in pools.values():
        u = d*(limit-close)
        if radius != "LIMIT":
            u = min(u, close*int(radius)/10000)
        low, high = 3*close, 3*close+(10000+3*d)*u
        qx, qy = qty.get(x, 0), qty.get(y, 0)
        left, right = two_blocks(qx, qy, nx, ny, low, high, free)
        lo += left
        hi += right
        cheap = 0 if free else low
        separate_lo += cheap*qy/ny-high*qx/nx
        separate_hi += high*qy/ny-cheap*qx/nx
        archived += low*(qy/ny-qx/nx)
    check(separate_lo <= lo <= archived <= hi <= separate_hi, pair, radius, mode, "nesting")
    return archived, (lo, hi), (separate_lo, separate_hi)


def flags(archived, lo, hi):
    return dict(strict=int(min(lo*archived, hi*archived) > 0),
                opposite=int(min(lo*archived, hi*archived) < 0),
                contains_zero=int(lo <= 0 <= hi), touch=int(lo*hi == 0))


def read_inputs(root):
    check(sha256((root/"kit.csv").read_bytes()).hexdigest() == KIT, "kit.csv")
    files = table(root/"kit.csv", "file")
    for name in ("accounts.csv", "positions.csv", "orders.csv"):
        check(sha256((root/name).read_bytes()).hexdigest() == files[name,]["sha256"], name)
    accounts = table(root/"accounts.csv", "execution", "model")
    positions = table(root/"positions.csv", "execution", "model", "security_id")
    orders = table(root/"orders.csv", "execution", "model", "security_id")
    check((len(accounts), len(positions), len(orders)) == (6, 106, 67), "coverage")
    state, pools = defaultdict(dict), defaultdict(dict)
    for (date, model), row in accounts.items():
        initial = F(row["signal_nav_usd"])
        subtotal = sum(F(row[k]) for k in ("signal_cash_usd", "payment_after_trades_usd",
                                           "closing_rights_usd"))
        stock = sum(int(p["held"])*F(p["close_usd"]) for k, p in positions.items()
                    if k[:2] == (date, model))
        state[date][model] = (initial, subtotal+stock)
    for (date, model, sid), row in orders.items():
        close = F(positions[date, model, sid]["close_usd"])
        limit = F(row["limit_usd"])
        side = row["side"]
        d = {"BUY": 1, "SELL": -1}[side]
        pool = pools[date].setdefault((sid, side), (close, limit, d, {}))
        check(pool[:3] == (close, limit, d) and d*(limit-close) >= 0, date, sid, side)
        pool[3][model] = int(row["qty"])
    check(sum(map(len, pools.values())) == 32, "pools")
    return state, pools


def audit(source, result):
    state, pools = read_inputs(source)
    bounds = table(result/"bounds.csv", "signal", "execution", "pair", "radius", "mode")
    thresholds = table(result/"thresholds.csv", "signal", "execution", "pair", "mode", "series")
    check(len(bounds) == 60 and len(thresholds) == 24, "output coverage")
    signatures = {k: defaultdict(int) for k in ("common", "independent")}
    for start, date in DATES.items():
        for pair in PAIRS:
            for mode in MODES:
                first = {s: dict(first_loss="NONE", first_opposite="NONE") for s in signatures}
                for radius in RADII:
                    key = start, date, pair, radius, mode
                    row = bounds[key]
                    archive, shared, separate = portfolio(state[date], pools[date], pair, radius, mode)
                    l, r = shared[0]-separate[0], separate[1]-shared[1]
                    fields = dict(archive_bp=archive, tighten_lo_bp=l, tighten_hi_bp=r, narrowing_bp=l+r)
                    for name, (lo, hi) in (("common", shared), ("independent", separate)):
                        fields[name+"_lo_bp"] = lo
                        fields[name+"_hi_bp"] = hi
                        signs = flags(archive, lo, hi)
                        for kind, v in signs.items():
                            fields[name+"_"+kind] = v
                            signatures[name][kind] += v
                        for kind, occurs in (("first_loss", not signs["strict"]),
                                             ("first_opposite", signs["opposite"])):
                            if occurs and first[name][kind] == "NONE":
                                first[name][kind] = radius
                    for k, val in fields.items():
                        check(row[k] == str(val), key, k)
                for name, events in first.items():
                    key = start, date, pair, mode, name
                    for column, value in events.items():
                        check(thresholds[key][column] == value, key, column)
    return dict(status="PASS", bounds=len(bounds), thresholds=len(thresholds), signs=signatures)


if __name__ == "__main__":
    try:
        print(json.dumps(audit(*map(Path, sys.argv[1:])), sort_keys=True))
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error, OSError) as exc:
        print(json.dumps(dict(status="STOP", reason=str(exc))))
        sys.exit(2)
