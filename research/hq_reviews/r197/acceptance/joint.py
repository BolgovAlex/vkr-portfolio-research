"""Сколько должен значить доллар до достижения цели"""

import argparse, csv, io, sys
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r197 import feed
from r197.feed import require
from r197.acceptance.app import analyze, render, deficit_change, decimal


def num(q, places=6):
    return decimal(q, places).replace(" ", "").replace(",", ".")


def cents(q):
    return num(Q(-(-100 * q // 1), 100), 2)


def assemble():
    summary, years, leverage, curve, detail = [], [], [], [], []
    for key, g, a, b in feed.cases():
        r = analyze(g, a, b)
        c, p, o, d, s = [
            r[k] for k in ("concave", "profile", "order", "deficits", "sensitivity")
        ]
        ratio = r["ratio"]
        summary.append(
            dict(
                key=key,
                n=len(g),
                wins=o["wins"],
                ties=o["ties"],
                losses=o["losses"],
                mean_delta=num(r["mean"]),
                log_bp=num(p["log_bp"]),
                gain_at_capital=num(d["at_targets"]["100000"]),
                best_target=num(r["z"]),
                best_gain=num(r["peak"]),
                mode=r["mode"],
                slope=None if ratio is None else num(ratio, 9),
                add_concave=cents(r["extra"]),
                add_rank=cents(r["first"]),
                add_paired=cents(r["paired"]),
                holds=c["holds"],
                equal=c["equal"],
                k=c["k"],
                changed_years=" ".join(map(str, s["changed"])),
            )
        )
        detail.append(
            dict(
                key=key,
                mean=r["mean"],
                best_target=r["z"],
                best_gain=r["peak"],
                slope=ratio,
                add_concave=r["extra"],
                add_rank=r["first"],
                add_paired=r["paired"],
            )
        )
        for y, rec in s["years"].items():
            require(
                rec["status"] == "PASS"
                and rec["n"] == sum(not m.includes(int(y)) for m in g),
                "исключения",
            )
            years.append(
                dict(
                    key=key,
                    excluded=y,
                    n=rec["n"],
                    add_concave=cents(Q(rec["supplement"])),
                    holds=rec["holds"],
                )
            )
        if key == "B-H/1":
            for m in g:
                leverage.append(
                    dict(
                        year=m.end[:4],
                        B=num(m.value[a]),
                        H=num(m.value[b]),
                        delta=num(m.value[a] - m.value[b]),
                        contribution=num(deficit_change(m, a, b, r["z"]) / len(g)),
                        at_capital=num(deficit_change(m, a, b, feed.CAPITAL) / len(g)),
                    )
                )
            nodes = {
                Q(n)
                for n in (0, 75000, 80000, 85000, 90000, 95000, 100000, 105000, 110000)
            }
            nodes.update(m.value[name] for m in g for name in (a, b))
            nodes.update(Q(v["low"]) for v in d["intervals"])
            for z in sorted(nodes):
                diff = sum(deficit_change(m, a, b, z) for m in g) / len(g)
                curve.append(
                    dict(
                        target=num(z),
                        gain=num(diff),
                        at_weight_13=num(r["mean"] + 12 * diff),
                    )
                )
    require(len(summary) == 36 and len(years) == 792, "число сравнений")
    return dict(
        summary=summary, exact=detail, exclusions=years, annual=leverage, targets=curve
    )


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


def build():
    from r197.acceptance.figure import chart

    tables = assemble()
    files = {f"{k}.csv": csv_bytes(rows) for k, rows in tables.items()}
    files["utility.svg"] = chart(tables)
    group = feed.outcomes()[1]
    files["example.txt"] = (
        render(group, analyze(group, "B", "H"), 100000, Q("85000"), Q(13)) + "\n"
    ).encode()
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
        print("MATCH R197", len(files), "files, 36 comparisons, 792 exclusions")
