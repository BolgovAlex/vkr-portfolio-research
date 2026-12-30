"""Применение обеих версий на ежемесячных составах и текущей матрице портфеля"""

import csv
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import fmean, median

sys.path.insert(0, str(Path(__file__).resolve().parent))
import outcomes as o

tape = o.pairs.tape
ROLE = o.HERE / "results"


def require(ok, where):
    if not ok:
        raise ValueError(where)


def save(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def audit_month(item, distances):
    s, e = item["start"], item["end"]
    (_, start, _), (_, end, _) = tape.months([s, e])
    start_map = {r["ticker"]: r["observed"] for r in start}
    end_map = {r["ticker"]: r for r in end}
    require(
        len(start_map) == len(start) and start_map.keys() == item["rows"].keys(),
        s + " состав",
    )
    decisions = Counter()
    for k, row in item["rows"].items():
        a, b = item["snapshot"][k], item["s03"][k]
        x, y = a["value"], b["value"]
        valid = (
            start_map[k]
            and k in end_map
            and end_map[k]["observed"]
            and not row["crossing"]
        )
        current = (
            valid and row["left"] == row["right"] and row["left"] in o.pairs.SOURCES
        )
        prior = valid and row["sessions"] == 21
        require(current == (row["factor"] is not None), s + " допуск коэффициента")
        require(x == (row["factor"] - 1 if current else None), s + " отношение")
        require(
            y == (end_map[k]["values"]["momentum_21"] if prior else None),
            s + " окно S03",
        )
        require(
            (a["reason"] == "OK") == current
            and (b["reason"] == "OK") == (y is not None),
            s + " причина",
        )
        exit_key = k not in end_map
        require((k in item["queue"]) == (exit_key or row["crossing"]), s + " очередь")
        decisions["exits"] += exit_key
        decisions["snapshot"] += x is not None
        decisions["s03"] += y is not None
        if x is not None and y is not None:
            decisions["both"] += 1
            distances.append(abs(x - y) * 10000)
            decisions["opposite_sign"] += x * y < 0
        if x is None and y is None:
            decisions["neither"] += 1
    return {
        "start": s,
        "end": e,
        "members": len(start),
        "queued": len(item["queue"]),
        **{
            f: decisions[f]
            for f in ("exits", "snapshot", "s03", "both", "neither", "opposite_sign")
        },
    }


def audit_matrix(items, matrix):
    counts = Counter()
    for k, line in matrix.items():
        complete = True
        for item, cell in zip(items, line, strict=True):
            if k not in item["rows"]:
                require(cell == o.OUTSIDE, "Вне состава")
                complete = False
                counts["outside"] += 1
                continue
            require(cell == item["snapshot"][k]["value"], "Матрица и изменение")
            defined = item["s03"][k]["value"] is not None
            counts["in_s03"] += defined
            if cell is None:
                complete = False
                counts["unknown_inside"] += 1
                counts["only_s03"] += defined
            else:
                counts["in_snapshot"] += 1
                counts["both"] += defined
        counts["full_snapshot"] += complete
    return {
        f: counts[f]
        for f in (
            "full_snapshot",
            "in_snapshot",
            "in_s03",
            "both",
            "only_s03",
            "unknown_inside",
            "outside",
        )
    }


def collect(root):
    months = []
    distances = []
    windows = []

    def record(item):
        months.append(audit_month(item, distances))

    for days, items, matrix in o.windows(o.pairs.LAST, root, each=True, check=record):
        query = o.read_history(days, items, matrix, "AAPL")
        row = {
            "asof": days[-1],
            "first": items[0]["start"],
            "last_end": items[-1]["end"],
            "members": len(matrix),
            "aapl_known": query["known"]["snapshot"],
            **audit_matrix(items, matrix),
        }
        require(
            row["in_snapshot"] + row["unknown_inside"] + row["outside"]
            == len(matrix) * 60,
            days[-1],
        )
        windows.append(row)
    require(len(months) == 359 and len(windows) == 300, "Длина")
    return months, windows, distances


def match(months, windows):
    def control(path):
        return tape.read(ROLE / (path + ".csv"))

    for m, ast, s3, s4 in zip(
        months,
        control("astra/output/months"),
        control("sol_3/output/months"),
        control("sol_4/output/monthly"),
        strict=True,
    ):
        require(
            m["start"] == ast["start"] == s3["start"] == s4["start"]
            and m["end"] == ast["end"] == s3["end"] == s4["end"],
            "Даты",
        )
        require(
            m["members"]
            == int(ast["members"])
            == int(s3["start_keys"])
            == int(s4["rows"]),
            "Состав",
        )
        require(
            m["s03"] == int(ast["exact"]) and m["both"] == int(ast["intersection"]),
            "S03",
        )
        require(
            m["snapshot"] == int(s4["known_changes"])
            and m["queued"] == int(s3["queue_keys"])
            and m["exits"] == int(s3["exits"]),
            "Смена состава",
        )
    for w, s1, s2 in zip(
        windows,
        control("sol_1/output/coverage"),
        control("sol_2/output/windows_aapl"),
        strict=True,
    ):
        require(
            w["asof"] == s1["signal"] == s2["asof"]
            and w["first"] == s1["first_start"] == s2["first_start"]
            and w["last_end"] == s1["last_end"] == s2["last_end"],
            "Окна",
        )
        require(
            w["members"] == int(s1["members"])
            and w["full_snapshot"] == int(s1["complete_rows"])
            and w["in_snapshot"] == int(s1["known_cells"])
            and w["outside"] == int(s1["outside_cells"]),
            "Матрица",
        )
        require(w["aapl_known"] == int(s2["new_factor_known"]), "История AAPL")


def run(dest, root):
    months, windows, distances = collect(root)
    match(months, windows)
    total = {
        k: sum(m[k] for m in months) for k in months[0] if k not in ("start", "end")
    }
    require(total["both"] == len(distances) > 0, "Пересечение")
    empty = [m for m in months if m["snapshot"] == 0]
    summary = {
        "signal_count": len(windows),
        "distinct_intervals": len(months),
        "pair_rows": total,
        "empty_snapshot_months": len(empty),
        "with_s03_in_empty": sum(m["s03"] > 0 for m in empty),
        "recovered_s03_in_empty": sum(m["s03"] for m in empty),
        "median_abs_difference_bp": median(distances),
        "mean_abs_difference_bp": fmean(distances),
        "non_equal": sum(delta > 0 for delta in distances),
        "fully_covered_windows": sum(
            w["full_snapshot"] == w["members"] for w in windows
        ),
        "first_signal": windows[0],
        "last_signal": windows[-1],
        "first_complete_snapshot": next(
            (w["asof"] for w in windows if w["full_snapshot"]), None
        ),
        "current_rows": sum(w["members"] for w in windows),
        "fully_observed_snapshot_rows": sum(w["full_snapshot"] for w in windows),
        "trading": "STOP",
        "observation_on_date": "UNKNOWN",
        "account_years": 0,
    }
    dest.mkdir()
    save(dest / "months.csv", months)
    save(dest / "windows.csv", windows)
    (dest / "summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
