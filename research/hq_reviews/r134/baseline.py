"""Ценность прогноза при неизменных целевых долях после затрат"""

import csv
from math import expm1, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def effect(a, b, months):
    return 10000 * expm1(log(a / b) * 12 / months)


def rows():
    path = HERE.parent / "r132/results/sol_1/output/accounts.csv"
    with path.open(encoding="utf-8") as f:
        data = list(csv.DictReader(f))
    for case in ("FREE", "FEE_3_S0"):
        for n in (270, 300):
            sub = [r for r in data if r["case"] == case and int(r["months"]) == n]
            books = {r["book"]: r for r in sub}
            if (
                len(sub) != 4
                or set(books) != set("HBME")
                or any(r["status"] != "OK" for r in sub)
            ):
                raise ValueError((case, n))
            for a, b in (("B", "H"), ("H", "M"), ("H", "E")):
                va, vb = [float(books[k]["nav"]) for k in (a, b)]
                yield [
                    case,
                    n,
                    books[a]["end"],
                    a,
                    b,
                    f"{va:.2f}",
                    f"{vb:.2f}",
                    f"{effect(va, vb, n):.4f}",
                    *[
                        f"{12 * float(books[k]['turnover_nav']) / n:.6f}"
                        for k in (a, b)
                    ],
                ]


def main():
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        "case,months,end,left,right,left_usd,right_usd,relative_annual_bp,turnover_left_year,turnover_right_year".split(
            ","
        )
    )
    out.writerows(rows())


if __name__ == "__main__":
    main()
