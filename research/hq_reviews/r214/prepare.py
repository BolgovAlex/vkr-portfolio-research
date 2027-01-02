"""Подготовить единую таблицу для разделения качества прогноза и роста счета"""

import argparse, csv, json, sys
from decimal import Decimal as D, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r214 import feed as f
from r214.feed import require


def table(i, keys, n):
    out = {}
    with (f.ROOT / f.INPUTS[i]).open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            key = tuple(r[k] for k in keys.split())
            require(None not in r and key not in out, "ключ")
            out[key] = r
    require(len(out) == n, "покрытие")
    return out


def same(a, b):
    require(abs(D(a) - D(b)) <= f.TOL, "разные знаменатели")


def counts(row, n):
    cells = {a: {b: int(row[a + "_" + b]) for b in f.LABELS} for a in f.LABELS}
    paired = sum(sum(x.values()) for x in cells.values())
    require(
        all(v >= 0 for r in cells.values() for v in r.values())
        and paired == int(row["paired"])
        and paired + int(row["unknown"]) == int(row["ready"]) == n,
        "попарные числа",
    )
    return cells


def scores(q, period, weight, n):
    nodes = {}
    for level in f.QUANTILES:
        r = q[period, weight, str(level)]
        require(int(r["months"]) == n and r["status"] == "OK", "уровень")
        z = {k: r[k] for k in [m + "_" + p for m in f.MODELS for p in ("bp", "hit")]}
        for m in f.MODELS:
            hit = D(z[m + "_hit"])
            require(0 <= hit <= 1 and D(z[m + "_bp"]) >= 0, "оценка")
            same(hit * 100 - level, r[m + "_error_pp"])
        same((D(z["B_bp"]) + D(z["H_bp"])) / 2 - D(z["MID_bp"]), r["half_saving_bp"])
        require(D(r["half_saving_bp"]) >= 0, "полусумма")
        nodes[str(level)] = z
    for group in f.GROUPS:
        ref = q[period, weight, group]
        require(int(ref["months"]) == n and ref["status"] == "OK", "период")
        for model, v in f.losses(dict(nodes=nodes), group).items():
            same(v, ref[model + "_bp"])
    return nodes


def prepare():
    q = table(0, "period weight level", 108)
    mass = table(1, "period weight", 9)
    pairs = table(2, "period weight first second", 21)
    capital = table(3, "period", 3)
    ranks = table(4, "period", 3)
    cases = {}
    for period, (months, n, end) in f.PERIODS.items():
        cap = capital[period,]
        rank = ranks[period,]
        require(
            cap["end"] == end
            and int(cap["months"]) == months
            and int(cap["active"]) == int(rank["ready"]) == n
            and cap["basis"] == ("STRICT" if period == "STRICT" else "FLAT"),
            "окно",
        )
        same(D(cap["B_usd"]) - D(cap["H_usd"]), cap["B_minus_H_usd"])
        for weight in f.WEIGHTS:
            m = mass[period, weight]
            require(
                int(m["ready"]) == int(m["used"]) == n
                and m["status"] == "OK"
                and int(m["zero_total"]) == int(m["unknown_dates"]) == 0,
                "наблюдаемость",
            )
            coverage = {
                key: int(m[key])
                for key in ("rows", "known_rows", "positive_known", "positive_unknown")
            }
            require(
                0
                < coverage["positive_known"]
                <= coverage["known_rows"]
                <= coverage["rows"]
                and coverage["positive_unknown"]
                <= coverage["rows"] - coverage["known_rows"],
                "объем",
            )
            p = D(m["mean_missing_share"])
            require(
                0 <= p <= 1
                and (
                    period != "STRICT"
                    or (p == 0 and coverage["known_rows"] == coverage["rows"])
                ),
                "масса пропусков",
            )
            d = {}
            for x, y in (("LOSS", "RANK"), ("LOSS", "GROWTH"), ("RANK", "GROWTH")):
                row = pairs[period, weight if x == "LOSS" else "UNWEIGHTED", x, y]
                require(
                    int(row["paired"])
                    == (int(rank["paired"]) if "RANK" in (x, y) else n),
                    "неизвестные ранги",
                )
                d[x + "_" + y] = counts(row, n)
            case = dict(
                id=period + "/" + weight,
                period=period,
                weight=weight,
                active=n,
                months=months,
                end=end,
                coverage=dict(coverage, mean_missing_share=m["mean_missing_share"]),
                nodes=scores(q, period, weight, n),
                counts=d,
                rank_unknown=int(rank["incomplete"]),
                account=dict(
                    basis=cap["basis"],
                    interval_relative_log_bp=cap["interval_relative_log_bp"],
                    end_difference_usd=cap["B_minus_H_usd"],
                ),
            )
            cases[period, weight] = case
    for weight in f.WEIGHTS:
        a, b, c = (cases[p, weight] for p in f.PERIODS)
        for group in c["counts"]:
            for i in f.LABELS:
                for j in f.LABELS:
                    require(
                        a["counts"][group][i][j] + b["counts"][group][i][j]
                        == c["counts"][group][i][j],
                        "общий период",
                    )
        for q in c["nodes"]:
            for name in c["nodes"][q]:
                same(
                    sum(D(x["nodes"][q][name]) * x["active"] for x in (a, b))
                    / c["active"],
                    c["nodes"][q][name],
                )
        same(
            sum(D(x["coverage"]["mean_missing_share"]) * x["active"] for x in (a, b))
            / c["active"],
            c["coverage"]["mean_missing_share"],
        )
    return list(cases.values())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    with localcontext() as ctx:
        ctx.prec = 55
        data = (json.dumps(prepare(), ensure_ascii=False, indent=2) + "\n").encode()
    file = f.HERE / "shared/forecasts.json"
    if p.parse_args().write:
        with file.open("xb") as dst:
            dst.write(data)
    else:
        require(file.read_bytes() == data, "контроль готового входа")
    print("MATCH R214 9 cases, 81 quantile rows, 27 group controls, 21 paired tables")
