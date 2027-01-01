"""Экспорт денежного охвата по четырем политикам"""

import csv
from io import StringIO
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, report


def table(rows):
    out = StringIO()
    w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def files():
    reports = [report(b, "100000.00") for b in feed.cases()]
    assigned = []
    requirements = []
    capital = []
    for r in reports:
        b = r["book"]
        x = r["scaled"]
        assigned.append(
            dict(
                book=b,
                assigned_usd=x["budget_usd"],
                **{k + "_pct": v for k, v in r["pct_assigned"].items()},
                **{k + "_usd": v for k, v in x["parts_usd"].items()},
                rounding_balance_usd=x["balance_usd"],
                fee_usd=x["fee_usd"],
            )
        )
        for t in r["goals"].values():
            requirements.append(
                dict(book=b, **{k: v for k, v in t.items() if k != "bounds"})
            )
        for scope, y in r["scopes"].items():
            c = y["cash_per_100k_nav"]
            p = y["priority"]
            phase = y["phase"]
            capital.append(
                dict(
                    book=b,
                    scope=scope,
                    inputs=p["n"],
                    **{
                        k: p[k]
                        for k in (
                            "targets",
                            "zero",
                            "missing",
                            "zero_count_pct",
                            "missing_count_pct",
                            "zero_budget_pct",
                            "missing_budget_pct",
                            "rank_reverses",
                        )
                    },
                    c_low_pct=phase["c_low_pct"] if phase else None,
                    c_high_pct=phase["c_high_pct"] if phase else None,
                    **{
                        k: c[k]
                        for k in (
                            "assigned_usd",
                            "cash_usd",
                            "missing_usd",
                            "rounding_usd",
                            "nominal_usd",
                            "fee_usd",
                            "reserve_usd",
                        )
                    },
                    change_usd=c["change"]["from_means_usd"],
                    break_even_bp=c["break_even"]["rate_bp"],
                )
            )
    return {
        "assigned.csv": table(assigned),
        "requirements.csv": table(requirements),
        "capital.csv": table(capital),
        "coverage.json": json.dumps(
            reports, ensure_ascii=False, indent=2, allow_nan=False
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
    print("MATCH 4 книги, 12 границ покрытия, 12 групп капитала")
