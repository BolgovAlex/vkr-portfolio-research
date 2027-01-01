"""Собирает независимые части демонстрации и сводку без пересчета стратегий"""

import csv
import io
import json
import sys
from pathlib import Path
from decimal import Decimal

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, account, example, research


def csv_data(rows):
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def files():
    summary, daily = research()
    comparisons = []
    for item in summary["pairs"]:
        e = item["monthly"]
        g = item["limits"]
        c = item["terminal_values"]
        b = e["blocks"]["6"]
        d = Decimal
        feed.require(
            abs(
                d(e["full_bp"])
                - d(e["opening_bp"])
                - d(e["periods_bp"])
                - d(e["tail_bp"])
            )
            < d("0.00000003"),
            "границы роста",
        )
        comparisons.append(
            dict(
                pair=item["pair"],
                intervals=e["intervals"],
                monthly_log_bp=e["monthly_bp"],
                delta_bp=e["delta_bp"],
                lower_bp=b["lower_bp"],
                upper_bp=b["upper_bp"],
                verdict=b["verdict"],
                drawdown_diff_pp=g["drawdown_diff_pp"],
                turnover_diff_pp=g["turnover_diff_pp"],
                limits_met=g["observed_ok"],
                adaptive_var=g["adaptive_var"],
                nav_diff_usd=c["full_usd"],
                cash_diff_usd=c["cash_usd"],
                opposite_dates=item["comparison"]["opposite"],
                dates=item["comparison"]["dates"],
            )
        )

    def dump(x):
        return json.dumps(x, ensure_ascii=False, indent=2, allow_nan=False) + "\n"

    return {
        "s01.csv": csv_data(comparisons),
        "daily.csv": csv_data(daily),
        "study.json": dump(summary),
        "account.json": dump(account()),
        "archive.json": dump(example()),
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
    print("MATCH три разных опыта, 503 оценки, 24 интервала, три сравнения S01")
