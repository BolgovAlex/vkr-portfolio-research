"""Парный рост в модели рынка и доступа. Свидетели и границы для любого закона."""

import argparse
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import io
from itertools import combinations
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE), str(HERE.parent)]
from r192 import feed
from r192.results.astra.api import growth
from r192.results.sol_1.api import admission
from r192.results.sol_2.api import account
from r192.results.sol_3.api import money
from r192.results.sol_4.api import access
from prepare import solve

PAIRS = ("B-H", "K-B", "K-H", "H-C", "B-C", "K-C")
LIMIT = F(1, 20)
RHS = feed.MARKET + (F(1, 2), F(0), F(0))
SCALE = 10**14
TOL = F(1, 10**8)


def require(ok, message):
    if not ok:
        raise ValueError(f"STOP {message}")


def fmt(n):
    v = F(n)
    return f"{D(v.numerator) / D(v.denominator):.12f}"


def costs(x, y):
    """Целочисленные границы логарифма с гарантией остатка ряда."""
    x, y = F(x), F(y)
    require(min(x, y) > 0, "capital")
    t = (x - y) / (x + y)
    k = 20
    base = 20000 * SCALE
    value = base * sum(t**i / i for i in range(1, 2 * k, 2))
    error = base * abs(t) ** (2 * k + 1) / ((2 * k + 1) * (1 - t * t))
    return (value - error) // 1, -((-(value + error)) // 1)


def column(k):
    i, j = divmod(k, 5)
    return (
        int(i == 0),
        int(i == 1),
        int(i == 2),
        int(j == 0),
        int(j == 1) - int(j == 2),
        int(j == 3) - int(j == 4),
    )


def check_law(q):
    require(len(q) == 15 and min(q) >= 0, "law")
    require(
        tuple(feed.mean(v, q) for v in zip(*(column(i) for i in range(15)))) == RHS,
        "margins",
    )


def witness(mix, vertices):
    require(all(F(row["weight"]) >= 0 for row in mix), "mix")
    q = tuple(
        sum(F(r["weight"]) * vertices[r["id"]][i] for r in mix) for i in range(15)
    )
    check_law(q)
    return q


def lower_bound(cost, q, bad):
    """Подобрать и проверить оценку снизу. В cost базисные пункты умножены на SCALE."""
    check_law(q)
    breach = feed.mean(bad, q)
    require(breach <= LIMIT, "VaR")
    support = [i for i, x in enumerate(q) if x]
    other = [i for i, x in enumerate(q) if not x]
    for active in [False, True] if breach == LIMIT else [False]:
        n = 6 + int(active)
        rows = [column(i) + ((-bad[i],) if active else ()) for i in range(15)]
        if len(support) > n:
            continue
        for extra in combinations(other, n - len(support)):
            y = solve([list(rows[i]) + [cost[i]] for i in support + list(extra)])
            if y is None or (active and y[-1] < 0):
                continue
            if any(feed.mean(row, y) > c for row, c in zip(rows, cost, strict=True)):
                continue
            if not active:
                y.append(F(0))
            value = feed.mean(RHS + (-LIMIT,), y)
            require(value == feed.mean(cost, q), "gap")
            return value / SCALE, [v / SCALE for v in y]
    raise ValueError("STOP certificate")


def books(rows, b):
    return [feed.START if b == "C" else row[b]["nav"] for row in rows]


def certificates(rows, vertices, stats, gate):
    proof = []
    weights = []
    bounds = {
        pair: [
            costs(x, y)
            for x, y in zip(books(rows, pair[0]), books(rows, pair[2]), strict=True)
        ]
        for pair in PAIRS
    }
    for pair in PAIRS:
        loss = [int(v < feed.START * D("0.75")) for v in books(rows, pair[0])]
        for restricted in (False, True):
            if restricted and pair not in gate["conditional"]:
                continue
            src = gate["conditional"][pair] if restricted else stats[pair]
            bad = loss if restricted else [0] * 15
            for key, sign in (("low", 1), ("high", -1)):
                mix = (
                    src[key + "_mix"]
                    if restricted
                    else [{"weight": "1", "id": src[key + "_id"]}]
                )
                q = witness(mix, vertices)
                low, high = zip(
                    *((a, b) if sign > 0 else (-b, -a) for a, b in bounds[pair])
                )
                bound, y = lower_bound(low, q, bad)
                achieved = feed.mean(high, q) / SCALE
                reported = sign * F(src[key])
                require(
                    0 <= achieved - bound < TOL
                    and bound - TOL <= reported <= achieved + TOL,
                    pair,
                )
                base = dict(
                    pair=pair, scope="VAR_LEFT" if restricted else "ALL", side=key
                )
                proof.append(
                    dict(
                        **base,
                        estimate_bp=fmt(src[key]),
                        outer_bp_exact=str(sign * bound),
                        inner_bp_exact=str(sign * achieved),
                        **dict(
                            zip(
                                (
                                    "m0",
                                    "m1",
                                    "m2",
                                    "published",
                                    "series",
                                    "separated",
                                    "lambda",
                                ),
                                map(str, y),
                                strict=True,
                            )
                        ),
                    )
                )
                weights.append(
                    dict(
                        **base,
                        violation=str(feed.mean(loss, q)),
                        **{
                            p: fmt(feed.mean([lo for lo, hi in b], q) / SCALE)
                            for p, b in bounds.items()
                        },
                        **{f"z{i}": str(v) for i, v in enumerate(q)},
                    )
                )
    return proof, weights


def span(obj, keys):
    return {
        f"{k}_{side}": fmt(obj[k][side])
        for k in keys.split()
        for side in ("low", "high")
    }


def assemble():
    rows = feed.cells()
    vertices = feed.vertices()
    args = (rows, vertices, feed.benchmarks())
    g, v, p, m, e = [f(*args) for f in (growth, admission, account, money, access)]
    require(all(z["status"] == "PASS" for z in (g, v, p, m, e)), "roles")
    proof, weights = certificates(rows, vertices, g, v)
    summary = []
    for pair in PAIRS:
        if pair in v["conditional"]:
            extra = span(v["conditional"], pair)
            lo, hi = extra[pair + "_low"], extra[pair + "_high"]
        else:
            lo = hi = None
        summary.append(
            dict(
                pair=pair,
                **{k: fmt(g[pair][k]) for k in ("low", "high", "series", "separated")},
                var_left_low=lo,
                var_left_high=hi,
            )
        )
    pairs = [
        dict(
            pair=pair,
            **span(p[pair], "drawdown turnover bad_drawdown bad_turnover"),
            **span(m[pair], "net fees claims without_claims"),
        )
        for pair in PAIRS[:3]
    ]
    access_table = [
        dict(
            book=b,
            p_low=fmt(v[b]["low"]),
            p_high=fmt(v[b]["high"]),
            **span(e[b], "blocked outside filled blocked_rate penalty_usd"),
        )
        for b in feed.BOOKS
    ]
    return dict(
        summary=summary,
        proof=proof,
        witnesses=weights,
        accounts=pairs,
        access=access_table,
    )


def csv_bytes(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def build():
    from figure import chart

    tables = assemble()
    files = {f"{k}.csv": csv_bytes(rows) for k, rows in tables.items()}
    files["growth.svg"] = chart(tables["summary"])
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    target = parser.parse_args().out
    files = build()
    if target:
        target.mkdir()
    for name, value in files.items():
        if target:
            (target / name).write_bytes(value)
        else:
            require((HERE / "output" / name).read_bytes() == value, name)
    if not target:
        print("MATCH R192", len(files), "files, 20 bounds, 45 accounts")
