"""Совместная проверка R79. Новых портфельных решений нет"""
import csv
from collections import defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import hashlib
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
R79 = HERE.parent / "r79"
SHARED = R79 / "shared"
YEARS = ("2019", "2020", "2021")
MODES = ("once", "separate")


def need(condition, *key):
    if not condition:
        raise ValueError(key)


def index(path, *fields):
    result = {}
    with path.open(newline="", encoding="utf-8") as file:
        for r in csv.DictReader(file):
            k = tuple(r[name] for name in fields)
            need(None not in r and None not in r.values() and k not in result, path.name, k)
            result[k] = r
    return result


def write(folder, name, fields, rows):
    with (folder / name).open("x", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(fields.split())
        for row in rows:
            need(len(row) == len(fields.split()), name)
            writer.writerow(row)


def decimal(x):
    return D(x.numerator) / D(x.denominator)


def sign(x):
    return (x > 0) - (x < 0)


def forecast(folder, signals):
    hashes = index(SHARED / "matrices.csv", "year", "signal", "method", "mode")
    rows = []
    for y in YEARS:
        data = index(SHARED / f"returns_{y}.csv", "signal", "method", "mode", "scenario")
        for year, s in sorted(signals):
            if year != y:
                continue
            for mode in MODES:
                stats = []
                for method in ("history", "boosted_market"):
                    gross, stream = [], hashlib.sha256()
                    for rank in range(1, 61):
                        r = data.pop((s, method, mode, str(rank)))
                        x = [float(r[f"r{n:02}"]) for n in range(1, 17)]
                        need(min(x) >= -1, y, s, rank)
                        stream.update(struct.pack("<16d", *x))
                        gross.append(1 + sum(map(F, x)) / 20)
                    need(stream.hexdigest() == hashes.pop((y, s, method, mode))["sha256"], s, mode)
                    mean = sum(gross) / 60
                    var = sum((x - mean) ** 2 for x in gross) / 60
                    log = sum(decimal(v).ln() for v in gross) / 60
                    stats.append((mean, log, var))
                (h, lh, vh), (b, lb, vb) = stats
                simple = decimal(b - h) * 10000
                log = (lb - lh) * 10000
                dh, db = (decimal(v).sqrt() * 10000 for v in (vh, vb))
                nums = (simple, log, log - simple, dh, db, db - dh, decimal(vb - vh) * 10**8)
                need(abs(log) > D("1e-40"), s, "log")
                rows.append([y, s, mode, *(format(v, ".18f") for v in nums),
                             sign(b-h), sign(log), sign(vb-vh)])
        need(not data, y)
    need(not hashes and len(rows) == 72, "grid")
    write(folder, "forecasts.csv", "year signal mode simple_bp log_bp log_minus_simple_bp "
          "vol_H_bp vol_B_bp vol_diff_bp variance_diff_bp2 simple_sign log_sign risk_sign", rows)


def accounts(folder, signals):
    actual = index(HERE.parent / "r70/archive/daily.csv", "year", "date", "model")
    sessions = index(SHARED / "sessions.csv", "year", "date", "model")
    names = index(SHARED / "active.csv", "year", "signal", "security_id")
    positions = index(SHARED / "holdings.csv", "year", "date", "security_id")
    need(set(actual) == set(sessions) and len(actual) == 2280 and len(names) == 576, "accounts")
    books = defaultdict(dict)
    for (y, d, i), row in positions.items():
        need((y, d, "H") in sessions, i)
        books[y, d][i] = tuple(int(row["post_" + m]) for m in "HBM")
    grid, req, claims = [], [], []
    for y, length in zip(YEARS, (253, 254, 253)):
        days = sorted({d for a, d, m in actual if a == y})
        need(len(days) == length and (y, days[0]) in signals, y)
        universe = set()
        for j, d in enumerate(days):
            ids = books[y, d]
            held = {i for i in ids if max(ids[i]) > 0}
            for z, m in enumerate("HBM"):
                a = sessions[y, d, m]
                need(int(a["signal"]) == int((y, d) in signals), y, d, m)
                need(sum(ids[i][z] > 0 for i in held) == int(a["positions"]), y, d, m)
            if (y, d) in signals:
                current = {i: int(r["ordinal"]) for (year, s, i), r in names.items() if (year, s) == (y, d)}
                need(sorted(current.values()) == list(range(1, 17)), y, d)
                universe.update(current)
                need(held <= universe, y, d)
                grid.append((y, d, len(held), len(held & set(current)), len(held - set(current)), len(universe)))
                for i in sorted(current, key=current.get):
                    req.append((y, d, current[i], i, *(ids.get(i, (0, 0, 0))), int(i in held)))
            if j:
                def diff(m, col):
                    return F(actual[y, d, m][col]) - F(actual[y, days[j-1], m][col])
                delta = [diff(m, "receivable_count") for m in "HBM"]
                if max(delta) > 0:
                    changes = [diff(m, "dividend_receivables_usd") for m in "HBM"]
                    traded = sum(tuple(int(positions[y, d, i]["pre_" + m]) for m in "HBM") != ids[i] for i in ids)
                    claims.append((y, d, *delta, *changes, traded))
    need(len(grid) == 36 and len(req) == 576, "active")
    write(folder, "signals.csv", "year signal held active_held outside_held union_size", grid)
    write(folder, "active.csv", "year signal ordinal security_id H B M held", req)
    write(folder, "claims.csv", "year date count_H count_B count_M usd_H usd_B usd_M changed_positions", claims)


def build(path):
    path.mkdir()
    signals = index(R79 / "decision_dates.csv", "year", "signal")
    with localcontext() as ctx:
        ctx.prec = 70
        forecast(path, signals)
        accounts(path, signals)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
