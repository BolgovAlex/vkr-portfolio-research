"""Сборка восемнадцати сравнений по опубликованным оценкам"""

import csv
import io
import json
import sys
from fractions import Fraction
from itertools import combinations
from math import comb, prod
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import select, feed
from r178.results.astra.api import free
from r178.results.sol_1.api import blocks
from r178.results.sol_2.api import _five_years
from r178.results.sol_3.api import participation
from r178.results.sol_4.api import bridge


def omit(series, years):
    full = {p.year for p in series if p.months == 12}
    feed.require(
        len(years) == len(set(years)) and set(years) <= full,
        "только различные полные годы",
    )
    remaining = [p for p in series if p.year not in years]
    feed.require(remaining, "пустой остаток")
    return feed.total(remaining)


def trace(series, front):
    sign = feed.sign(feed.total(series))
    for k, row in enumerate(front["frontier"]):
        r = omit(series, row["years"])
        feed.require(
            row["k"] == len(row["years"]) == k
            and row["months"] == sum(p.months for p in series) - 12 * k
            and Fraction(*row["ratio"]) == r,
            "свидетель границы",
        )
    for field, cut in (("loss_k", 0), ("reverse_k", -1)):
        first = next(
            (
                x
                for x in front["frontier"]
                if sign * feed.sign(Fraction(*x["ratio"])) <= cut
            ),
            None,
        )
        feed.require((first["k"] if first else None) == front[field], field)
    return front["frontier"][front["loss_k"]] if front["loss_k"] is not None else None


def minimum_sets(series, k):
    whole = [p for p in series if p.months == 12]
    base = feed.total(series)
    sign = feed.sign(base)
    rows = []
    for excluded in combinations(whole, k):
        r = base / prod(p.ratio for p in excluded)
        if sign * feed.sign(r) <= 0:
            rows.append(
                dict(
                    years=[p.year for p in excluded],
                    bp=feed.log_bp(r),
                    sign=feed.sign(r),
                )
            )
    return dict(possible=comb(len(whole), k), changes=rows)


def csv_text(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def files():
    summary = []
    annual = []
    details = []
    bridges = {
        pair: bridge(*(feed.series(pair, n) for n in (264, 270, 300)))
        for pair in feed.PAIRS
    }
    for pair, n, s in feed.cases():
        a, b = free(s), blocks(s)
        w = select(pair, n)
        groups = participation(s)
        five = _five_years(s)
        base = feed.total(s)
        feed.require(
            a["base"] == b["base"] == w["ratio"] == feed.exact(base), "начальный рост"
        )
        feed.require(
            prod(Fraction(*g["ratio"]) for g in groups.values() if g["months"]) == base
            and sum(g["months"] for g in groups.values()) == n,
            "разложение по доступности",
        )
        feed.require(
            prod(
                Fraction(*x["ratio"])
                for x in bridges[pair]["parts"]
                if x["end"] <= w["end"]
            )
            == base,
            "разложение по границам истории",
        )
        fa, fb = trace(s, a), trace(s, b)
        feed.require(a["frontier"][1]["ratio"] == b["frontier"][1]["ratio"], "один год")
        data = dict(
            pair=pair,
            months=n,
            groups=groups,
            five=five,
            any_first=fa,
            block_first=fb,
            single_loss=b["single_loss"],
            single_reverse=b["single_reverse"],
        )
        if n == 270 and pair in ("H-M", "B-H"):
            data["sets"] = minimum_sets(s, a["loss_k"])
            feed.require(bool(data["sets"]["changes"]), "нет минимального набора")
        details.append(data)
        row = dict(
            pair=pair,
            months=n,
            phase=w["phase"],
            start=w["start"],
            end=w["end"],
            ready=sum(p.left.ready for p in s),
            left_end_usd=w["left"]["closing_usd"],
            right_end_usd=w["right"]["closing_usd"],
            log_bp=w["bp"],
            monthly_log_bp=w["mean_bp"],
            single_year=a["frontier"][1]["years"][0],
            after_one_bp=a["frontier"][1]["bp"],
        )
        for name, front, first in (("any", a, fa), ("block", b, fb)):
            row[name + "_loss"] = front["loss_k"]
            row[name + "_reverse"] = front["reverse_k"]
            row[name + "_years"] = " ".join(map(str, first["years"])) if first else None
            row[name + "_remaining_bp"] = first["bp"] if first else None
        row.update(
            positive_5y=five["positive"],
            zero_5y=five["zero"],
            negative_5y=five["negative"],
        )
        whole = [p for p in s if p.months == 12]
        for name, criterion in (("min", min), ("max", max)):
            excluded = criterion(whole, key=lambda p: base / p.ratio)
            row[name + "_single_year"] = excluded.year
            row[name + "_remaining_bp"] = feed.log_bp(base / excluded.ratio)
        summary.append(row)
        for p, r in zip(s, w["rows"], strict=True):
            feed.require(
                p.year == r["year"] and p.ratio == Fraction(*r["ratio"]),
                "годовая строка",
            )
            annual.append(
                dict(
                    pair=pair,
                    horizon=n,
                    year=p.year,
                    start=r["start"],
                    end=r["end"],
                    phase=r["phase"],
                    months=p.months,
                    ready=p.left.ready,
                    left_active=p.left.active,
                    right_active=p.right.active,
                    log_bp=r["bp"],
                    after_exclusion_bp=feed.log_bp(base / p.ratio)
                    if p.months == 12
                    else None,
                )
            )
    return {
        "comparisons.csv": csv_text(summary),
        "contributions.csv": csv_text(annual),
        "details.json": json.dumps(
            dict(cases=details, bridge=bridges), ensure_ascii=False, indent=2
        )
        + "\n",
    }


if __name__ == "__main__":
    for name, value in files().items():
        target = HERE / "output" / name
        if sys.argv[1:] == ["--write"]:
            target.write_bytes(value.encode())
        else:
            feed.require(
                not sys.argv[1:] and target.read_bytes() == value.encode(), name
            )
    print("MATCH 18 сравнений, 6 пар, 3 горизонта")
