"""Чтение сохраненных CSV и точная проверка значений без импорта модулей R22"""
import csv
from itertools import product
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run as a


def value(u, q, mode):
    # Другое представление последней операции once, с аппаратной или библиотечной fma
    lo, mid, hi = q
    x = (0., .05, .50, .95, 1.)
    y = (max(-1., lo-(mid-lo)/6), lo, mid, hi, hi+(hi-mid)/6)
    i = sum(bound < u for bound in x)-1
    dy, dx = y[i+1]-y[i], x[i+1]-x[i]
    if mode == "once":
        return math.fma(dy/dx, u-x[i], y[i])
    return y[i]+(dy/dx)*(u-x[i])


def index(path, names):
    rows = a.read_csv(path)
    keyed = {tuple(r[k] for k in names.split()):r for r in rows}
    a.check(len(rows) == len(keyed), path.name+" duplicate")
    return keyed


def verify(root, out):
    info = a.load(out/"result.json")
    a.check(info["status"] == "PASS" and not a.read_csv(out/"issues.csv"), "status")
    for filename, sha in info["sha256"].items():
        a.check(a.digest((out/filename).read_bytes()) == sha, filename)
    dates = [r["signal"] for r in a.read_csv(root/a.GRID/"windows.csv")]
    q, ranks = [a.load(root/file)["signals"] for file in (a.FCAST, a.RANK)]
    forecasts = index(out/"forecasts.csv", "signal method security_id")
    spans = index(out/"intervals.csv", "signal scenario")
    matrices = index(out/"matrices.csv", "signal method interp")
    checks = index(out/"checks.csv", "signal model interp")
    balances = index(out/"balances.csv", "signal model")
    a.check([len(t) for t in (forecasts, spans, matrices, checks, balances)] == [384,720,48,12,6], "coverage")
    a.check({r["file"] for r in matrices.values()} == {p.relative_to(out).as_posix()
            for p in (out/"matrices").iterdir()} and len(list((out/"matrices").iterdir())) == 48, "file set")
    for day in dates:
        ids = q[day]["ids"]
        for i, original in enumerate(ranks[day]["complete_intervals"], 1):
            row = spans[day, str(i)]
            a.check([row[k] for k in ("origin","entry","exit")] == original and row["weight"] == "1/60", (day,i))
            a.check([(int(row[f"rank_{j:02}"])-.5)/60 for j in range(1,17)] == ranks[day]["ranks"][i-1],
                    ("rank order",day,i))
        for method, models in a.METHODS.items():
            for j, sid in enumerate(ids):
                row = forecasts[day, method, sid]
                a.check(row["books"] == models and int(row["ordinal"]) == j+1 and
                        [float(row[k]) for k in ("q05","q50","q95")] == q[day]["forecasts"][method][j],
                        (day,method,sid))
    for day, method, mode in product(dates, a.METHODS, a.MODES):
        row = matrices[day,method,mode]
        p = out/row["file"]
        a.check(row["books"] == a.METHODS[method] and a.digest(p.read_bytes()) == row["file_sha256"], row["file"])
        with p.open(encoding="utf-8", newline="") as stream:
            header, *rows = csv.reader(stream)
        a.check(header == q[day]["ids"] == ranks[day]["ids"] and len(rows) == 60, row["file"])
        data = bytearray()
        for i, line in enumerate(rows):
            a.check(len(line) == 16, (row["file"],i))
            for j, field in enumerate(line):
                x = float(field)
                u = ranks[day]["ranks"][i][j]
                expected = value(u, q[day]["forecasts"][method][j], mode)
                item = struct.pack("<d", x)
                a.check(item == struct.pack("<d", expected) and math.isfinite(x) and x >= -1,
                        (row["file"],i+1,j+1))
                data.extend(item)
        sha = a.digest(data)
        a.check(len(data) == 7680 and sha == row["matrix_sha256"], row["file"])
        if day in dates[:2]:
            for model in a.METHODS[method]:
                c = checks[day,model,mode]
                a.check(all(c[k] == sha for k in ("matrix_sha256", "r22_exact", "r22_binary64",
                                                  "nominal_exact", "nominal_binary64")), (day,model,mode))
    for day in dates[:2]:
        a.check(len({balances[day,m]["ranks_sha256"] for m in "HBM"}) == 1, day+" ranks")
        a.check(balances[day,"H"]["forecast_sha256"] == balances[day,"M"]["forecast_sha256"], day+" history")
        a.check(all(balances[day,m]["forecast_same"] == "1" for m in "HBM"), day+" forecast")
    print("PASS 384 forecast triples, 720 intervals, 11520 ranks")
    print("PASS 48 files, 46080 binary64 values, 48 matrix and 48 CSV digests")
    print("PASS 8 control matrices, 48 proof comparisons, 6 archived and nominal inputs")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
