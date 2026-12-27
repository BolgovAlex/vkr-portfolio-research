"""Общий горизонт при разрывах учебных последовательностей"""
import csv
from itertools import combinations
from math import log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
sys.path.insert(0, str(ROUND / "results/sol_2"))
from prefix import common_prefix

START = 100000000000
MODELS = "HBM"
CHANGE = {"H": 10000000, "B": 20000000, "M": 5000000}


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def cases(year, days):
    for lost in (None, 1, 127, 252):
        # Для M первое неизвестное закрытие, остальные книги продолжаются
        paths = {m: [{"date": d, "nav_micro": START + i * CHANGE[m], "status": "OK"}
                     for i, d in enumerate(days)] for m in MODELS}
        if lost is not None:
            paths["M"][lost:] = [dict(date=days[lost], nav_micro=None, status="UNKNOWN")]
        results = common_prefix(paths)
        last = 252 if lost is None else lost - 1
        for group in ("H-B", "H-M", "B-M", "H-B-M"):
            limit = 252 if group == "H-B" else last
            need(results[group]["transitions"] == limit and results[group]["last_date"] == days[limit],
                 group, lost, results)
        for i, j in combinations(MODELS, 2):
            pair = i + "-" + j
            def nav(m, t):
                return paths[m][t]["nav_micro"]
            diff = ""
            if last:
                growth = log(nav(i, last) / nav(i, 0)) - log(nav(j, last) / nav(j, 0))
                need(abs(growth - log(nav(i, last) / nav(j, last))) < 1e-14, year, pair)
                diff = format(10000 * growth, ".10f")
            yield (year, days[lost] if lost else "", pair, days[last], last,
                   results[pair]["transitions"], "OK" if last else "UNKNOWN", diff)
    for book in paths.values():
        del book[17]
    try:
        broken = common_prefix(paths)
    except (ValueError, KeyError, TypeError, RuntimeError, AssertionError):
        return
    need(isinstance(broken, dict) and broken.get("status") == "STOP", year, "common gap accepted")


def main(dest):
    with (ROUND.parent / "r82/shared/calendar.csv").open(newline="") as source:
        grid = list(csv.DictReader(source))
    totals = []
    for year in ("2019", "2021"):
        days = [row["date"] for row in grid if row["year"] == year and row["trading"] == "1"]
        need(len(days) == 253, year)
        totals.extend(cases(year, days))
    with dest.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow("year first_missing_m pair last_date transitions diagnostic_pair_transitions "
                        "status log_diff_bp".split())
        writer.writerows(totals)
    print("MATCH 8 common horizons, 24 pair contrasts, 2 rejected gaps")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
