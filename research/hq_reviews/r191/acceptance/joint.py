"""Совместимость роста и двух мер потери на общих вероятностях М04."""

import argparse
import csv
import io
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE)]
from r191 import feed
from r191.results.astra import api as growth
from r191.results.sol_1 import api as sensitivity
from r191.results.sol_2 import api as risk
from r191.results.sol_3 import api as buffer
from r191.results.sol_4 import api as paired

P = feed.WEIGHTS
TAIL, LIMIT = F(1, 20), F(1, 4)
TESTS = ("marginal", "full_log", "full_optimum")


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def decimal(x):
    return D(x.numerator) / D(x.denominator)


def fmt(x):
    return format(decimal(x), ".16f")


def extreme(d):
    """Наилучшая строка вероятностей в шаре радиуса d при общем порядке режимов."""
    require(0 <= d <= 1 - P[2], "TV")
    q0 = max(0, P[0] - d)
    q2 = P[2] + d
    return (q0, 1 - q0 - q2, q2)


def tail(losses, q):
    """Левый квантиль и верхняя средняя потеря, включая атом на границе."""
    left = TAIL
    es = F(0)
    for loss, weight in zip(losses, q, strict=True):
        es += min(left, weight) * loss
        if weight > left:
            return loss, es / TAIL
        left -= weight
    raise ValueError("STOP tail")


def dot(c, q):
    return sum(a * b for a, b in zip(c, q, strict=True))


def zero(c):
    """Линейная граница на участках до и после исчерпания худшего режима."""
    require(c[0] < c[1] < c[2] and dot(c, P) < 0 < c[2], "growth order")
    residual = dot(c, extreme(P[0]))
    if residual >= 0:
        return -dot(c, P) / (c[2] - c[0])
    return P[0] - residual / (c[2] - c[1])


def frontier(book, rows, shifts, measures):
    returns = [F(r["nav_usd"]) / F(feed.CASH) - 1 for r in rows]
    losses = [-x for x in returns]
    require(
        losses[0] > LIMIT > losses[1] > losses[2] and P[0] > TAIL and P[1] > TAIL, book
    )
    # При переносе d до исчерпания худшего режима во всем хвосте хватает двух исходов
    dv = P[0] - TAIL
    de = P[0] - TAIL * (LIMIT - losses[1]) / (losses[0] - losses[1])
    for key, d in (("var_shift", dv), ("es_shift", de)):
        require(abs(F(measures[key]["tv"]) - d) < F(1, 10**15), key)
    require(tail(losses, extreme(de))[1] == LIMIT, "ES")
    coefficients = (
        returns,
        [F(decimal(1 + x).ln()) for x in returns],
        [x / (1 + x) for x in returns],
    )
    for name, c in zip(TESTS, coefficients, strict=True):
        bound = zero(c)
        require(abs(F(shifts[name]["tv"]) - bound) < F(1, 10**15), name)
        d = max(bound, dv, de)
        q = extreme(d)
        score = dot(c, q)
        var, es = tail(losses, q)
        strict = name != "full_optimum"
        attained = score > 0 if strict else score >= 0
        require(
            score >= 0 and var <= es <= LIMIT and dot(c, extreme(bound)) == 0, "joint"
        )
        require(sum(abs(a - b) for a, b in zip(P, q, strict=True)) / 2 == d, "distance")
        yield dict(
            book=book,
            criterion=name,
            strict=int(strict),
            var_tv=fmt(dv),
            es_tv=fmt(de),
            growth_tv=fmt(bound),
            joint_tv=fmt(d),
            attained=int(attained),
            q0=fmt(q[0]),
            q1=fmt(q[1]),
            q2=fmt(q[2]),
            var_at_boundary=fmt(var),
            es_at_boundary=fmt(es),
            growth_at_es_boundary=fmt(dot(c, extreme(de))),
        )


def assemble():
    with localcontext() as ctx:
        ctx.prec = 70
        early = feed.books("R19")
        a = growth.study()
        s = sensitivity.study()
        t = risk.study()
        u = buffer.study()
        w = paired.coverage(early, feed.books("R77"))
        require(all(r["M"]["status"] == "UNKNOWN" for r in (a, s, t, u)), "M")
        require(
            w["R77"]["B-H"]["gap_status"] == "UNKNOWN"
            and w["R19"]["B-H"]["gap_status"] == "PASS",
            "versions",
        )
        require(
            a["pair"]["cash_unique"] and D(a["pair"]["min_b_minus_h_usd"]) > 0, "cash"
        )
        require(
            abs(D(a["pair"]["log_gap_bp"]) - D(w["R19"]["B-H"]["log_gap_bp"]))
            < D("1e-12"),
            "paired",
        )
        summary = []
        limits = []
        for b in ("H", "B"):
            require(
                D(a[b]["mean_return"]) < 0 and D(a[b]["optimal_x"]) == 0,
                "participation",
            )
            require(
                D(u[b]["loss_fraction"]) <= D("0.25") < D(u[b]["previous_fraction"]),
                "reserve",
            )
            summary.append(
                dict(
                    book=b,
                    mean_return=a[b]["mean_return"],
                    log_full_bp=a[b]["log_full_bp"],
                    optimal_x=a[b]["optimal_x"],
                    var95=t[b]["var95"],
                    es95=t[b]["es95"],
                    max_x_es=t[b]["max_x_es"],
                    reserve_usd=u[b]["reserve_usd"],
                    common_reserve_usd=u["common"]["reserve_usd"],
                    common_log_bp=u["common"][b + "_log_bp"],
                )
            )
            limits.extend(frontier(b, early[b], s[b], t[b]))
        coverage = [
            dict(
                version=v,
                pair=pair,
                **{
                    k: row[k]
                    for k in (
                        "paired_mass",
                        "unknown_mass",
                        "known_log_contribution_bp",
                        "ratio_boundary",
                        "gap_status",
                        "log_gap_bp",
                    )
                },
            )
            for v in ("R19", "R77")
            for pair, row in w[v].items()
        ]
        return dict(summary=summary, frontiers=limits, coverage=coverage)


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
    files["frontiers.svg"] = chart(tables["frontiers"])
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
        print("MATCH R191", len(files), "files, 6 boundaries, 2 versions")
