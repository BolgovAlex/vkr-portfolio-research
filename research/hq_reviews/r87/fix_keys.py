"""Даты и выпуски R87 до обращения к историческим носителям."""

import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
KEY = "year signal date security_id".split()


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def key(row):
    return tuple(row[k] for k in KEY)


def build():
    focus = {key(r): r for r in read(HQ / "r86/acceptance/output/priority.csv")}
    dates = {k[:3] for k in focus}
    selected = []
    for year in ("2019", "2021"):
        for r in read(HQ / "r80/panel" / ("closes_" + year + ".csv")):
            k = key(r)
            if k[:3] not in dates or (not r["ordinal"] and k not in focus):
                continue
            if k in focus:
                assert r["cents"] == "" and focus[k]["candidate_cents"]
            selected.append(
                dict(zip(KEY, k, strict=True))
                | dict(ordinal=r["ordinal"], focus=int(k in focus), control_cents=r["cents"])
            )
    assert len(focus) == 20 and len(dates) == 19
    assert {key(r) for r in selected if r["focus"]} == set(focus)
    assert len(set(map(key, selected))) == len(selected) == 307 and all(
        sum(1 for r in selected if key(r)[:3] == d and r["ordinal"]) == 16 for d in dates
    )
    assert sum(bool(r["control_cents"]) for r in selected) == 287
    return sorted(selected, key=key)


if __name__ == "__main__":
    items = build()
    with (HERE / "keys.csv").open("x", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, list(items[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(items)
