"""Проверка одной грани на состоянии 31.01.2020 без оптимизатора и торгового движка"""
import argparse
import csv
import gzip
import json
import struct
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "inputs.json").read_bytes())
DAY = "2020-01-31"
FEE, CAP, LIMIT = F(3, 10000), F(4, 5), F(1, 10)
HOLD = ("PAYX", "PEP", "RSG", "VZ")
FREE = ("DTE", "FE", "JNJ", "KMB", "WMT")
TOP = ("DGX", "SYY")


def load(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(path.name)
    return data


def interpolate(u, q, once):
    low, mid, high = q
    xp = [0., .05, .5, .95, 1.]
    yp = [max(-1., low - (mid-low)/6), low, mid, high, high + (high-mid)/6]
    if u in xp:
        return yp[xp.index(u)]
    j = next(i for i in range(4) if xp[i] < u < xp[i+1])
    slope = (yp[j+1] - yp[j]) / (xp[j+1] - xp[j])
    dx = u - xp[j]
    if once:
        return float(F(slope) * F(dx) + F(yp[j]))
    return slope * dx + yp[j]


def argument(matrix, current, extra):
    # Порядок и формат аргументов M2, без вызова решателя
    def packed(v, shape=None):
        return "<f8", shape or (len(v),), struct.pack(f"<{len(v)}d", *v)

    size = 16 + extra
    ext = [v for row in matrix for v in row + [min(row)]*extra]
    key = ("markowitz", packed(ext, (60, size)), packed([1/60]*60), packed([.1]*16+[0.]*extra),
           packed(current), 3., .0003, .8)
    return sha256(repr(key).encode()).hexdigest()


def dot(x, y):
    return sum(a*b for a, b in zip(x, y, strict=True))


def eliminate(matrix, rhs=None):
    # У полной ковариации проверяем положительность ведущих миноров
    # Для равенств грани используем то же исключение с правой частью
    a = [row.copy() for row in matrix]
    n = len(a)
    for j in range(n):
        pivot = a[j][j]
        assert pivot != 0 and (rhs is not None or pivot > 0)
        for i in range(j+1, n):
            factor = a[i][j] / pivot
            for k in range(j+1, n):
                a[i][k] -= factor * a[j][k]
            if rhs is not None:
                rhs[i] -= factor * rhs[j]
    if rhs is not None:
        for i in reversed(range(n)):
            rhs[i] = (rhs[i] - dot(a[i][i+1:], rhs[i+1:])) / a[i][i]
        return rhs


def certificate(matrix, names, current):
    # Четыре позиции вне состава имеют нулевую цель, их продажа входит в оборот
    n = len(names)
    assert n == 16 and len(current) == 20
    columns = [list(map(F, col)) for col in zip(*matrix, strict=True)]
    mu = [sum(col)/60 for col in columns]
    cov = [[dot(x, y)/60 - a*b for y, b in zip(columns, mu)] for x, a in zip(columns, mu)]
    eliminate(cov)
    stay, buys, top = [[names.index(t) for t in group] for group in (HOLD, FREE, TOP)]
    total = CAP * (1 + FEE*(sum(current[:n]) - sum(current[n:]))) / (1 + CAP*FEE)
    w = [F(0)]*n
    for i in stay:
        w[i] = current[i]
    for i in top:
        w[i] = LIMIT*total/CAP
    # Пять равных предельных выгод и равенство суммарного веса
    a = [[3*cov[i][j] for j in buys] + [F(1)] for i in buys]
    a.append([F(1)]*len(buys) + [F(0)])
    rhs = [mu[i] - 3*dot(cov[i], w) for i in buys] + [total - sum(w)]
    solution = eliminate(a, rhs)
    assert solution is not None
    *values, marginal = solution
    for i, value in zip(buys, values, strict=True):
        w[i] = value
    turnover = sum(abs(w[i]-current[i]) for i in range(n)) + sum(current[n:])
    after = 1 - FEE*turnover
    assert min(current) >= 0 and sum(current) <= 1
    assert sum(w) == total == CAP*after and min(w) >= 0
    assert all(w[i] <= LIMIT*after and (w[i] == LIMIT*after) == (i in top) for i in range(n))
    gross = [after + dot(w, map(F, row)) for row in matrix]
    assert min(gross) >= F(1, 10**9)
    grad = [mu[i] - 3*dot(cov[i], w) for i in range(n)]
    beta = [grad[i]-marginal if i in top else F(0) for i in range(n)]
    lam = (marginal - FEE*(1+LIMIT*sum(beta))) / (1 + CAP*FEE)
    width = FEE*(1 + CAP*lam + LIMIT*sum(beta))
    assert lam > 0 and all(beta[i] > 0 for i in top)
    slack = {}
    for i in range(n):
        residual = grad[i] - lam - beta[i]
        if i in stay:
            assert w[i] == current[i] > 0 and abs(residual) < width
            slack[names[i]] = width - abs(residual)
        elif i in buys + top:
            assert w[i] > current[i] and residual == width
        else:
            assert w[i] == current[i] == 0 and residual <= width
    return {"lambda": float(lam), "band_half_width": float(width),
            "hold_slack": {k: float(slack[k]) for k in HOLD},
            "min_gross": float(min(gross)), "positive_pivots": n}


def compare(base, work, native):
    def source(name):
        k = f"research/mop_dynamic_policy/{name}/result.json"
        return json.loads(load(base/k, PINS["files"][k]))

    book = source("nominal_backtest")["branches"]["markowitz_standard"]
    ranks = source("monthly_rank_tape")["signals"]
    forecasts = source("nominal_forecast_tape")["signals"]
    records = json.loads(load(work/"run/identity.json", PINS["identity_book"]))
    tape = json.loads(gzip.decompress(load(work/"identity.json.gz", PINS["identity_tape"])))
    assert book["daily"][:22] == records["daily"][:22] and book["daily"][21]["date"] == DAY
    first = book["signals"][DAY]
    actual = records["signals"][DAY]
    for field in ("positions", "settled_cash_usd", "unsettled_sales_usd", "nav_usd", "dividend_receivables_usd"):
        assert first[field] == actual[field]
    held = {k: int(v) for k, v in first["positions"].items()}
    quotes = [(k, F(str(p))) for day, k, p, _ in tape["marks"] if day == DAY and k in held]
    prices = dict(quotes)
    assert len(prices) == len(quotes) == len(held) == 11
    nav = F(first["nav_usd"])
    assert sum(held[i]*prices[i] for i in held) == F(book["daily"][21]["marked_positions_usd"])
    checks, proof = {}, {}
    for day, expected in PINS["first_inputs"].items():
        rank, fc = ranks[day], forecasts[day]
        ids = fc["ids"]
        assert ids == rank["ids"] and len(set(ids)) == 16 and fc["last_train_exit"] < day
        assert rank["matched"] == len(rank["ranks"]) == 60 and rank["probability_per_row"] == 1/60
        start = book["signals"][day]
        assert start["positions"] == (first["positions"] if day == DAY else {})
        extra = sorted(set(start["positions"]) - set(ids))
        shares = [held[i]*prices[i]/nav if day == DAY and i in held else F(0) for i in ids+extra]
        binary = [float(h) for h in shares]
        params = fc["forecasts"]["history"]
        separate, single = [[[interpolate(u, q, once) for u, q in zip(row, params, strict=True)]
                             for row in rank["ranks"]] for once in (False, True)]
        archived_ids, prob, data = tape["study"][day]
        assert archived_ids == ids and data == separate and prob == [1/60]*60
        if native:
            import numpy as np
            from scenarios import build_scenarios
            assert np.__version__ == "2.3.5"
            result = build_scenarios(np.asarray(rank["ranks"]), np.asarray(params), left_scale=1)
            assert result.tolist() == single
        found = argument(separate, binary, len(extra))
        assert found == expected
        diffs = [abs(a-b) for x, y in zip(separate, single) for a, b in zip(x, y)]
        checks[day] = {"separate": found, "once": argument(single, binary, len(extra)),
                       "changed": sum(d > 0 for d in diffs), "max_difference": max(diffs)}
        if day == DAY:
            for tag, mat in (("separate", separate), ("once", single)):
                proof[tag] = {rep: certificate(mat, rank["tickers"], weights)
                              for rep, weights in (("exact", shares), ("binary64", list(map(F, binary))))}
    witness = {}
    for symbol in HOLD:
        i = ranks[DAY]["tickers"].index(symbol)
        key = ranks[DAY]["ids"][i]
        h = held[key]*prices[key]/nav
        assert nav*h/prices[key] == held[key]
        targets = {"nearest": str(float(h)), "archive": first["targets"][key], "M2": actual["targets"][key]}
        with localcontext() as ctx:
            ctx.prec = 40
            price = D(prices[key].numerator) / D(prices[key].denominator)
            orders = {name: int(D(first["nav_usd"])*D(w)/price) - held[key] for name, w in targets.items()}
        for name, ledger in (("archive", book), ("M2", records)):
            batch, = [batch for stamp, _, batch in ledger["submitted"] if stamp == DAY]
            assert orders[name] == {k: int(q) for k, q, _ in batch}.get(key, 0)
        witness[symbol] = {"shares": held[key], "ratio": str(h), "targets": targets,
                           "signed_orders": {"exact_ratio": 0, **orders}}
    return dict(arguments=checks, KKT=proof, fractions=witness)


def main():
    if not __debug__:
        raise RuntimeError("Нужны включенные проверки")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("--work", type=Path, default=HERE/"M2_work")
    parser.add_argument("--mac", action="store_true", help="Проверить также NumPy в исходной среде Mac")
    parser.add_argument("--print", action="store_true")
    args = parser.parse_args()
    if args.mac:
        import sys
        key = "research/mop_dynamic_policy/scenarios.py"
        load(args.base/key, PINS["files"][key])
        sys.path.insert(0, str((args.base/key).parent))
    result = compare(args.base, args.work, args.mac)
    if args.print:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        assert result == json.loads((HERE/"certificate.json").read_bytes())
        print("PASS 2 inputs, 4 certificates, 4 lot boundaries")


if __name__ == "__main__":
    main()
