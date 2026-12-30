"""Публичная граница повтора R119. Проверка вложений и единиц без доступа к выпускам"""

import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parent
HQ = BASE.parent
S = BASE / "shared"


def require(x, label):
    if not x:
        raise ValueError(label)


def rows(p):
    with p.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def source():
    meta = json.loads((S / "scope.json").read_text())
    require(
        set(meta["public"])
        == {"months.csv", "gaps.csv", "incidence.csv", "follow.csv"},
        "files",
    )
    for name, digest in meta["public"].items():
        require(
            hashlib.sha256((S / name).read_bytes()).hexdigest() == digest, "content"
        )
    calendar = rows(S / "months.csv")
    wide = rows(HQ / "r118/shared/wide.csv")
    outcomes = {
        (r["month"], r["group"]): r for r in rows(HQ / "r114/shared/outcomes.csv")
    }
    cells = rows(S / "gaps.csv")
    for group, allowed, suffix in (
        ("all", {"short", "9", "60"}, ""),
        ("p9", {"9", "60"}, "9"),
        ("p60", {"60"}, "60"),
    ):
        total = Counter()
        q = Counter()
        for r in cells:
            if r["band"] in allowed:
                total[r["month"]] += int(r["n"])
                q[r["month"]] += int(r["n"]) * int(r["q"])
        for i, (r, w) in enumerate(zip(calendar, wide, strict=True)):
            m = r["month"]
            require(
                (m, r["signal"], r["end"]) == (w["month"], w["signal"], w["end"]),
                "dates",
            )
            names = (group if suffix else "full", "strict" + suffix, "quoted" + suffix)
            if i < int(suffix or 0):
                require(
                    all(r[k] == "UNKNOWN" for k in names) and not total[m], "history"
                )
                continue
            n, p, u = [int(r[k]) for k in names]
            require(0 <= p <= u <= n and n - p == total[m] and u - p == q[m], "cohorts")
            if group == "p9":
                require(n == int(w["p_features"]) and p == int(w["p_label"]), "p9")
            else:
                x = outcomes[m, group]
                require(
                    [n, p, u]
                    == [int(x[k]) for k in ("n", "strict_month", "quoted_month")],
                    "public",
                )
    return cells, {r["month"]: i for i, r in enumerate(calendar)}


def verify():
    cells, months = source()
    follow = rows(S / "follow.csv")
    incidence = rows(S / "incidence.csv")
    reference = rows(HQ / "r118/acceptance/output/history.csv")
    require(len(months) == 600 and len(reference) == 4, "size")
    for row in reference:
        y = row["years"]
        first = 600 - int(y) * 12
        freq = Counter(
            s for t in range(months[row["first_t"]], 600) for s in range(t - 61, t - 1)
        )
        for mode in ("P", "Q"):
            counts = Counter()
            grouped = Counter()
            for r in cells:
                if r["band"] == "short" or (mode == "Q" and r["q"] == "1"):
                    continue
                t = months[r["month"]]
                n = int(r["n"])
                now = r["band"] == "60" and t >= first
                for k, v in (
                    ("train_pairs", freq[t] > 0),
                    ("train_uses", freq[t]),
                    ("current", now),
                    ("common", now and t >= months[row["first_t"]]),
                    ("same", now and freq[t] > 0),
                ):
                    counts[k] += n * v
                    if k in ("train_pairs", "current", "common") and v:
                        grouped[k, r["end_price"]] += n
            if mode == "P":
                require(
                    [counts[k] for k in ("train_pairs", "train_uses", "current")]
                    == [
                        int(row[k])
                        for k in ("pair_missing", "use_missing", "incomplete_pairs")
                    ],
                    "R118",
                )
            for k, v in counts.items():
                require(
                    sum(
                        int(r["issues"]) * int(r[k])
                        for r in incidence
                        if r["years"] == y and r["scenario"] == mode
                    )
                    == v,
                    "histogram",
                )
            for task in ("train", "current", "common"):
                for target, hs in (
                    ("price", (1, 3, 12)),
                    ("p9", (12, 60)) if task == "train" else ("p60", (60, 120)),
                ):
                    for h in hs:
                        selected = Counter()
                        for r in follow:
                            if (
                                r["years"],
                                r["population"],
                                r["target"],
                                int(r["horizon"]),
                            ) != (y, task, target, h) or (
                                mode == "Q" and r["q"] == "1"
                            ):
                                continue
                            f = r["first"]
                            require(
                                f in ("NO", "CENSORED")
                                or {"price": 1, "p9": 9, "p60": 60}[target]
                                <= int(f)
                                <= h,
                                "future",
                            )
                            selected[r["end_price"]] += int(r["n"])
                        require(
                            selected
                            == {
                                price: v
                                for (k, price), v in grouped.items()
                                if k == ("train_pairs" if task == "train" else task)
                            },
                            "follow",
                        )
    print("MATCH 600 / 4 / 2")


if __name__ == "__main__":
    verify()
