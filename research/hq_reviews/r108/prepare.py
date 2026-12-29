"""Совместить месяцы двух источников по времени без соединения по инструментам"""

import csv
import hashlib
import itertools
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF = HERE / "reference"


def need(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def required(r, k):
    if not r.get(k):
        raise ValueError("UNKNOWN " + k)
    need(r[k].isascii() and r[k].isdecimal(), k)
    return int(r[k])


def descending(v):
    return all(a >= b for a, b in itertools.pairwise(v))


COUNTS = "n positive negative zero blank full signed gap1 gap2_5 gap6plus tail21 tail63 tail126".split()


def count(r):
    if r["status"] != "OK":
        raise ValueError("UNKNOWN окно")
    v = {k: required(r, k) for k in COUNTS}
    n = v["n"]
    need(n == sum(v[k] for k in ("positive", "negative", "zero", "blank")), "цены")
    need(n == sum(v[k] for k in ("full", "gap1", "gap2_5", "gap6plus")), "пробелы")
    need(
        descending([v[k] for k in ("positive", "tail21", "tail63", "tail126", "full")]),
        "история",
    )
    need(v["full"] <= v["signed"] <= v["positive"] + v["negative"], "котировки")
    return v


def by_signal(counts, mask, groups):
    summary = []
    lines = iter(groups)
    for i, (r, a) in enumerate(zip(counts, mask, strict=True)):
        stamp = r["signal"]
        need(
            stamp == a["signal"]
            and a["return_month"] == f"{1972 + i // 12}-{i % 12 + 1:02}",
            "дата",
        )
        v = count(r)
        n = v["n"]
        need(n == required(r, "type10") + required(r, "type11"), "тип")
        need(
            required(r, "raw")
            == n
            + sum(
                required(r, k) for k in ("missing_code", "other_type", "other_exchange")
            ),
            "допуск",
        )
        totals = dict.fromkeys(COUNTS, 0)
        for j in ("1", "2", "3"):
            total = 0
            for label in ("SMALL", "MID", "LARGE", "UNKNOWN"):
                row = next(lines, None)
                need(
                    row
                    and (row["signal"], row["exchange"], row["size"])
                    == (stamp, j, label),
                    "корзина",
                )
                g = count(row)
                need(label == "UNKNOWN" or g["n"] == g["positive"], "размер")
                total += g["n"]
                for k in totals:
                    totals[k] += g[k]
            need(total == required(r, "ex" + j), "площадка")
        need(totals == v, "суммы")
        summary.append(
            dict(
                return_month=a["return_month"],
                **r,
                panel1=required(a, "n1"),
                panel62=required(a, "n62"),
            )
        )
    need(next(lines, None) is None, "лишняя строка")
    return summary


def check_pairs(rows, transitions, terminal):
    for r, n, t in zip(rows[:-1], rows[1:], transitions, strict=True):
        need(t["signal"] == r["signal"] and t["next_signal"] == n["signal"], "пара")
        v = {k: required(t, k) for k in t if k not in ("signal", "next_signal")}
        gone = v["absent"] + v["unknown_code"] + v["excluded"]
        need(
            v["kept"] + gone == int(r["n"]) and v["kept"] + v["entered"] == int(n["n"]),
            "переход",
        )
        need(
            max(v["swap"], v["kept_positive"]) <= v["kept"]
            and v["off_positive"] <= gone - v["absent"],
            "выход",
        )
        need(
            all(
                v["full_" + k] <= v[f]
                for k, f in [
                    ("absent", "absent"),
                    ("excluded", "excluded"),
                    ("unknown", "unknown_code"),
                    ("kept", "kept_positive"),
                    ("exit_positive", "off_positive"),
                ]
            ),
            "подмножества",
        )
        need(
            sum(
                v["full_" + k]
                for k in ("absent", "unknown", "excluded", "kept", "broken")
            )
            == int(r["full"]),
            "потеря истории",
        )
        need(
            v["full_absent"]
            <= v["full_no_positive"]
            <= int(r["full"]) - v["full_kept"] - v["full_exit_positive"],
            "цена выхода",
        )
    for r, t in zip(rows, terminal, strict=True):
        need(r["signal"] == t["signal"], "конечный фильтр")
        kept = [required(t, k) for k in ("kept", "positive_kept", "full_kept")]
        need(
            descending(kept)
            and descending(
                [required(r, k) - x for k, x in zip(("n", "positive", "full"), kept)]
                + [0]
            ),
            "вложение",
        )
    need(rows[-1]["n"] == terminal[-1]["kept"], "последняя дата")


def main(dest):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ")
        need(
            hashlib.sha256((HERE.parents[2] / name).read_bytes()).hexdigest() == sha,
            name,
        )
    table = by_signal(
        read(REF / "current.csv"),
        read(HERE.parent / "r107/shared/breadth.csv"),
        read(REF / "groups.csv"),
    )
    need(len(table) == 600, "месяцы")
    check_pairs(table, read(REF / "changes.csv"), read(REF / "terminal.csv"))
    dest.mkdir()
    with (dest / "months.csv").open("x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=table[0], lineterminator="\n")
        w.writeheader()
        w.writerows(table)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
