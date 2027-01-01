"""Отбор уже опубликованных счетов до первой подстановки"""

import argparse
import csv
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r194 import feed as f


def build():
    calendar = f.rows(f.ROOT / f.INPUTS[-1])
    ready = {"1996-12-31": 0}
    prev = "1996-12-31"
    f.require(len(calendar) == 300, "календарь")
    for step, r in enumerate(calendar[:270], 1):
        f.require(
            r["strict"] == "True"
            and int(r["step"]) == step
            and r["day"] == prev
            and r["ready"] in ("True", "False")
            and r["end"] > prev,
            step,
        )
        ready[r["end"]] = ready[prev] + int(r["ready"] == "True")
        prev = r["end"]
    f.require(prev == "2019-06-28" and calendar[270]["strict"] == "False", "конец")
    result = []
    for b, path in zip(f.BOOKS, f.INPUTS[:-1], strict=True):
        data = f.rows(f.ROOT / path)
        for k, r in enumerate(data):
            if int(r["months"]) > 270:
                continue
            f.require(
                r["phase"] == ("START" if k == 0 else "STRICT") and r["book"] == b,
                (b, k),
            )
            result.append(
                dict(
                    book=b,
                    date=r["date"],
                    months=r["months"],
                    ready=ready[r["date"]],
                    nav_usd=r["nav_usd"],
                    fees_usd=r["cumulative_fees_usd"],
                )
            )
    f.decode(result)
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=f.FIELDS, lineterminator="\n")
    w.writeheader()
    w.writerows(result)
    return out.getvalue().encode("utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    output = build()
    if args.write:
        with f.FILE.open("xb") as file:
            file.write(output)
    f.require(output == f.FILE.read_bytes(), "общий срез")
    print("calendar 264 + 6, 4 x 24")
