"""Общая опора номиналов R145 и R146 на одних и тех же активных месяцах"""

import csv
from itertools import combinations
import json
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r146 import feed


def evidence(columns):
    data = np.column_stack([np.ones(205), *columns])
    feed.require(data.shape == (205, 16), "Ожидаются пять номиналов на трех счетах")
    # Любые четыре даты затрагивают не больше четырех из восьми блоков
    blocks = np.array_split(np.arange(len(data)), 8)
    scaled = data / np.linalg.norm(data, axis=0)
    tested = 0
    for keep in combinations(blocks, 4):
        matrix = scaled[np.concatenate(keep)]
        small = np.linalg.svd(matrix, compute_uv=False)[-1]
        feed.require(small > 1e-9, "Нельзя исключить восстановление малой группы")
        tested += 1
    return dict(columns=data.shape[1], months=len(data), full_rank_subsets=tested)


def check(rows):
    columns = []
    for book in feed.BOOKS:
        active = [r for r in rows if r["book"] == book and r["ready"]]
        feed.require(
            len(active) == 205 and all(r["wipe"] and r["guard"] for r in active),
            "Состав счетов",
        )
        raw, cap, wipe3, wipe10, guard = zip(
            *[
                (
                    sum(r["x"]),
                    r["cap"]["stock"],
                    feed.old.protect(r, max(r["due"], r["remaining"]), 3, 0)["plan"][
                        "stock"
                    ],
                    r["wipe"]["stock"],
                    r["guard"]["stock"],
                )
                for r in active
            ],
            strict=True,
        )
        columns.extend(
            np.asarray(v, dtype=float) for v in (raw, cap, wipe3, wipe10, guard)
        )
        residual = [
            x - y + z - w for x, y, z, w in zip(raw, cap, wipe10, wipe3, strict=True)
        ]
        feed.require(sum(abs(v) > feed.EPS for v in residual) >= 5, "Разность с R145")
        delta = sum(a - b for a, b in zip(guard, wipe10, strict=True))
        for sample, n in (("all", 270), ("active", 205)):
            with (HERE.parent / "results/sol_1/output/amounts.csv").open(
                newline=""
            ) as src:
                (record,) = [
                    row
                    for row in csv.DictReader(src)
                    if (row["book"], row["sample"], row["metric"])
                    == (book, sample, "returned_1")
                ]
            feed.require(
                abs(float(record["mean"]) - float(100 * delta / n)) < 5.01e-7,
                "Номиналы Sol 1",
            )
        with (HERE.parent / "results/sol_4/output/rates.csv").open(newline="") as src:
            (record,) = [
                row
                for row in csv.DictReader(src)
                if row["book"] == book and row["slip_bp"] == "0"
            ]
        feed.require(
            abs(float(record["vs_wipe_mean_pp"]) - float(100 * delta / 270)) < 5.01e-9,
            "Номиналы Sol 4",
        )
    return evidence(columns)


if __name__ == "__main__":
    print(
        json.dumps(check(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True)
    )
