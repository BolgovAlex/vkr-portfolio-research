"""Число наборов пропусков, допускающих потерю каждого строгого знака R52."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
import csv
from math import comb, inf
from pathlib import Path
import sys

INPUT = Path(__file__).resolve().parents[1] / "r52" / "inputs"
SCOPE = "PREFIX_R25_R33"


def require(ok, *where):
    if not ok:
        raise ValueError(("STOP", *where))


def read(name, *fields):
    data = {}
    with (INPUT / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        for row in csv.DictReader(src):
            key = " ".join(row[k] for k in fields)
            require(row["scope"] == SCOPE and key not in data, name, key)
            data[key] = row
    return data


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as dst:
        table = csv.DictWriter(dst, list(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def halves(values):
    # Неограниченные потери не попадают в списки конечных сумм
    finite = [[0]]
    for value in values:
        if value == inf:
            continue
        finite.append([])
        for k in range(len(finite) - 1, 0, -1):
            finite[k].extend(x + value for x in finite[k - 1])
    return [sorted(a) for a in finite]


def count(values, gap):
    mid = len(values) // 2
    left, right = halves(values[:mid]), halves(values[mid:])
    above, zero = [0] * (len(values) + 1), [0] * (len(values) + 1)
    for i, xs in enumerate(left):
        for j, ys in enumerate(right):
            for x in xs:
                n = bisect_left(ys, gap - x)
                above[i + j] += n
                zero[i + j] += bisect_right(ys, gap - x, lo=n) - n
    for k, (positive, equal) in enumerate(zip(above, zero)):
        total = comb(len(values), k)
        negative = total - positive - equal
        largest = sum(sorted(values, reverse=True)[:k])
        require(0 <= negative <= total and (positive == total) == (largest < gap)
                and (negative > 0) == (largest > gap), "count", k)
        yield dict(missing=k, total=total, always_positive=positive,
                   minimum_zero=equal, can_be_negative=negative)


def first(damage, k, target):
    # Первый допустимый набор. Проверяем, получится ли дополнить префикс
    ordered = sorted(damage)
    chosen = []
    for i, key in enumerate(ordered):
        if len(chosen) == k:
            break
        rest = sorted((damage[t] for t in ordered[i + 1:]), reverse=True)
        if damage[key] + sum(rest[:k - len(chosen) - 1]) >= target:
            chosen.append(key)
            target -= damage[key]
    require(len(chosen) == k and target <= 0, "selection")
    return chosen


def evaluate(keys, coef, values, const):
    return const + sum(coef[k] * values[k] for k in keys)


def run(folder):
    keys = read("keys", "key")
    forms = read("forms", "model", "variant")
    require(len(keys) == 29 and len(forms) == 9, "inputs")
    actual = {k: int(r["value"]) for k, r in keys.items()}
    for k, r in keys.items():
        require(int(r["low"]) <= actual[k] <= int(r["high"]), k)
    claims = {"BM": ("B FULL", "M FULL"), "MH": ("M FULL", "H FULL")}
    claims.update({"G_" + m: (m + " FULL", m + " OLD") for m in "HBM"})
    results, singles, limits = [], [], []
    for name, (a, b) in claims.items():
        def diff(k):
            return int(forms[a][k]) - int(forms[b][k])

        const = diff("constant_micro")
        gap = diff("known_micro")
        coef = {k: diff(k) for k in keys}
        require(gap == evaluate(keys, coef, actual, const) > 0, name)
        for mode in ("OPEN", "BAND20"):
            ends, drop = {}, {}
            for k, r in keys.items():
                if mode == "OPEN" and k.startswith("P:"):
                    end = 0 if coef[k] >= 0 else None
                else:
                    end = int(r["low"] if coef[k] >= 0 else r["high"])
                ends[k] = end if coef[k] else actual[k]
                drop[k] = inf if end is None else coef[k] * (actual[k] - end)
            for unit in ("key", "security_id"):
                groups = defaultdict(list)
                for k, r in keys.items():
                    groups[r[unit]].append(k)
                require(len(groups) == (29 if unit == "key" else 22), unit)
                info = dict(claim=name, mode=mode, unit=unit, full_micro=gap, scope=SCOPE)
                damage = {g: sum(drop[k] for k in members) for g, members in groups.items()}
                for g, d in sorted(damage.items()):
                    singles.append(dict(info, group=g, symbol=keys[groups[g][0]]["symbol"],
                                        loss_micro="INF" if d == inf else d,
                                        guaranteed_positive=int(d < gap)))
                rows = list(count(list(damage.values()), gap))
                results.extend(dict(info, **r) for r in rows)
                for strict in (0, 1):
                    flag = "negative" if strict else "nonpositive"
                    bad = [r for r in rows if r["can_be_negative"] or
                           (not strict and r["minimum_zero"])]
                    if not bad:
                        limits.append(dict(info, condition=flag, minimum="IMPOSSIBLE",
                                           groups="", changes="", example_micro=""))
                        continue
                    size = bad[0]["missing"]
                    chosen = first(damage, size, gap + strict)
                    changed = actual.copy()
                    for g in chosen:
                        for k in groups[g]:
                            if ends[k] is None:
                                changed[k] += (gap + strict - 1) // (-coef[k]) + 1
                            else:
                                changed[k] = ends[k]
                    value = evaluate(keys, coef, changed, const)
                    require(value <= -strict, "example", name, mode, unit, flag)
                    changes = " ".join(f"{k}={changed[k]}" for k in sorted(keys)
                                       if changed[k] != actual[k])
                    limits.append(dict(info, condition=flag, minimum=size,
                                       groups=" ".join(chosen), changes=changes, example_micro=value))
    folder.mkdir()
    write(folder, "missing_counts", results)
    write(folder, "missing_one", singles)
    write(folder, "missing_limits", limits)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
