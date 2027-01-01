"""Общее решение при полном исполнении и взнос до исполнения"""

import argparse, csv, io, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r196 import feed
from r196.feed import require
from r196.acceptance.app import diagnose, render, quantities, MODELS


def assemble():
    plans, misses, summary = [], [], []
    for key, s, rule, r, base in feed.cases():
        d = diagnose(s, rule, r, base)
        plans.append(
            dict(
                key=key,
                rule=rule,
                r=r,
                base=quantities(base),
                sells=quantities(d["sells"]),
                **{
                    k: d[k]
                    for k in (
                        "turnover",
                        "base_turnover",
                        "loss",
                        "base_loss",
                        "base_deposit",
                        "mandatory_deposit",
                        "cash",
                        "new_claim",
                        "nav",
                        "lower",
                        "upper",
                        "protection",
                        "deposit_one_miss",
                    )
                },
                **{m: d["base_ok"][m] for m in MODELS},
                **{f"first_bad_{m}": d["base_first_bad_bp"][m] for m in MODELS},
            )
        )
        for name, value in d["one_miss"].items():
            misses.append(
                dict(
                    key=key,
                    unfilled_name=name,
                    deposit=value,
                    status="EXIT_REQUIRED" if value is None else "CASH",
                )
            )
    require(len({p["key"] for p in plans}) == len(plans) == 72, "сценарии")
    for r in feed.RADII:
        for rule in feed.RULES:
            rows = [p for p in plans if p["rule"] == rule and p["r"] == r]
            deposits = [
                p["deposit_one_miss"] for p in rows if p["protection"] == "CASH"
            ]
            summary.append(
                dict(
                    rule=rule,
                    r=r,
                    paths=len(rows),
                    prior_failed=sum(not p["independent"] for p in rows),
                    common_only=sum(p["common"] and not p["independent"] for p in rows),
                    prior_max_deposit=max(p["base_deposit"] for p in rows),
                    more_turnover=sum(p["turnover"] > p["base_turnover"] for p in rows),
                    max_added=max(p["turnover"] - p["base_turnover"] for p in rows),
                    bounds_met=sum(p["lower"] == p["upper"] for p in rows),
                    no_sales=sum(p["protection"] == "NO_SALES" for p in rows),
                    exit_required=sum(p["protection"] == "EXIT_REQUIRED" for p in rows),
                    can_prefund=len(deposits),
                    prefund_min=min(deposits, default=None),
                    prefund_max=max(deposits, default=None),
                )
            )
    return dict(summary=summary, plans=plans, misses=misses)


def csv_bytes(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue().encode()


def build():
    from r196.acceptance.figure import chart

    tables = assemble()
    files = {f"{k}.csv": csv_bytes(rows) for k, rows in tables.items()}
    files["protection.svg"] = chart(tables)
    files["example.txt"] = (
        render(diagnose(feed.previous.accounts()["H/half"], "caps", 100)) + "\n"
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
        print("MATCH R196", len(files), "files, 72 cases")
