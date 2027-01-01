"""Извлечение завершенных книг и перечисление вершин без торгового запуска."""

import argparse
import csv
import io
import json
import sys
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


def require(test, label):
    if not test:
        raise ValueError(f"STOP {label}")


def account(r, dates):
    s = r["summary"]
    a = r["accounting"]
    require(
        r["status"] == "complete"
        and r["missing_input"] is None
        and r["last_reconciled_date"] == "2020-12-30"
        and (r["sessions"], r["decisions"]) == (253, 12),
        "period",
    )
    require(
        D(a["maximum_nav_error_usd"]) == 0
        and D(a["terminal_nav_usd"]) == D(s["terminal_nav_usd"]) > 0,
        "NAV",
    )
    require(
        D(a["fees_usd"])
        == D(s["commissions_usd"])
        == D(a["traded_notional_usd"]) * D("0.0003"),
        "fee",
    )
    require(D(a["ending_unsettled_sales_usd"]) == 0, "sales")
    errors = r["execution_refusals"]
    blocked = errors.get("no_independent_positive_volume_on_session", 0)
    outside = errors["outside_presubmitted_limit"]
    if dates:
        on_closed = r["submitted_on_removed_keys"]
        require(
            r["matches_published_before_mask_including_july_signal"]
            and set(on_closed) <= set(dates)
            and on_closed == r["refused_for_removed_access"]
            and sum(on_closed.values()) == blocked,
            "mask",
        )
    require(s["submitted_lines"] == s["filled_lines"] + blocked + outside, "orders")
    return [
        a["terminal_nav_usd"],
        a["fees_usd"],
        a["ending_receivables_usd"],
        a["maximum_drawdown"],
        s["traded_notional_over_mean_nav"],
        s["submitted_lines"],
        s["filled_lines"],
        blocked,
        outside,
    ]


def outcomes():
    raw, stress = ((feed.ROOT / n).read_bytes() for n in feed.INPUTS)
    a, b = (json.loads(buf, parse_float=D) for buf in (raw, stress))
    (receipt,) = [r for r in b["inputs"] if r["path"] == feed.INPUTS[0]]
    require(receipt["sha256"] == sha256(raw).hexdigest(), "version")
    require(
        a["calendar"]
        == b["calendar"]
        == dict(origin="2019-12-31", terminal="2020-12-30", marks=253, transitions=252),
        "calendar",
    )
    require(
        a["market_weights"]
        == b["market_weights"]
        == {str(i): str(x) for i, x in enumerate(feed.MARKET)},
        "market",
    )
    days = ("2020-08-03", "2020-09-01", "2020-10-01", "2020-11-02")
    for j, (m, n) in zip(
        feed.ACCESS[1:], ((0, 1), (2, 3), (0, 2), (1, 3)), strict=True
    ):
        require(
            b["masks"][j]["dates"] == [days[m], days[n]]
            and b["masks"][j]["removed_trade_keys"] == 544,
            "dates",
        )
    yield ("regime", "access", "book", *feed.AMOUNTS, *feed.COUNTS)
    for i, access in feed.KEYS:
        regime = str(i)
        if access == "published":
            group = a["books"][regime] | a["price_objective_10bp"]["books"][regime]
            dates = []
        else:
            group = b["books"][regime][access]
            dates = b["masks"][access]["dates"]
        for key, name in zip(
            feed.BOOKS,
            ("historical_standard", "boosted_standard", "boosted_risk_10bp"),
            strict=True,
        ):
            yield i, access, key, *account(group[name], dates)


def column(i, j):
    return [int(i == k) for k in range(3)] + [
        int(j == "published"),
        int(j == "series_0") - int(j == "series_1"),
        int(j == "separated_0") - int(j == "separated_1"),
    ]


def solve(matrix):
    """Исключение по целым строкам, дроби только при чтении решения."""
    n = len(matrix)
    for k in range(n):
        pos = next((i for i in range(k, n) if matrix[i][k]), None)
        if pos is None:
            return None
        matrix[k], matrix[pos] = matrix[pos], matrix[k]
        row = matrix[k]
        for i, r in enumerate(matrix):
            if k != i and r[k]:
                matrix[i] = [row[k] * x - r[k] * y for x, y in zip(r, row, strict=True)]
    return [F(r[-1], r[i]) for i, r in enumerate(matrix)]


def enumerate_vertices():
    coef = [column(i, j) for i, j in feed.KEYS]
    # Масштаб правой части 18, исходный вес каждого режима и доступ 1/2
    rhs = [2, 8, 8, 9, 0, 0]
    found = set()
    for subset in combinations(range(len(coef)), len(rhs)):
        a = [[coef[j][i] for j in subset] + [v] for i, v in enumerate(rhs)]
        basic = solve(a)
        if basic is None or min(basic) < 0:
            continue
        z = [F(0)] * len(coef)
        for j, x in zip(subset, basic, strict=True):
            z[j] = x / 18
        found.add(tuple(z))
    require(found, "empty")
    yield [f"m{i}_{j}" for i, j in feed.KEYS]
    yield from sorted(found)


def table(rows):
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode()


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    outputs = {"accounts": table(outcomes()), "vertices": table(enumerate_vertices())}
    for key, buf in outputs.items():
        path = feed.HERE / "shared" / (key + ".csv")
        if args.write:
            with path.open("xb") as f:
                f.write(buf)
        else:
            require(path.read_bytes() == buf, key)
        print("coverage", key, buf.count(b"\n") - 1)
