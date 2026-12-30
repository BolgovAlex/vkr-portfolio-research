"""Совместный расчет на закрепленном срезе разработки без обучения и сделок."""

import argparse
import csv
import gzip
import importlib.util
import json
from collections import Counter, defaultdict
from datetime import datetime
from math import comb, fsum, isclose
from pathlib import Path
from statistics import fmean

P = Path(__file__).resolve().parents[1]
MODES = ("SYNC", "SHIFT", "SORT")


def load(role, name):
    spec = importlib.util.spec_from_file_location(
        name, P / "results" / role / f"{name}.py"
    )
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


pick = load("sol_2", "selection")
scenario = load("astra", "scenarios")
stats = load("sol_1", "moments")
holder = load("sol_3", "holder")
attrition = load("sol_4", "attrition")


def require(ok, where):
    if not ok:
        raise ValueError(f"STOP {where}")


def rows(name):
    with (gzip.open if name.endswith(".gz") else open)(
        P / name, "rt", encoding="utf-8", newline=""
    ) as f:
        yield from csv.DictReader(f)


def table(name, *fields):
    data = {}
    for row in rows(name):
        key = tuple(row[k] for k in fields)
        require(key not in data, (name, key))
        data[key] = row
    return data


def close(x, y):
    require(isclose(float(x), float(y), rel_tol=1e-11, abs_tol=1e-14), (x, y))


def fractions(matrix, k):
    # Сумма произведений для разных столбцов через квадрат суммы по строке
    weights = []
    for col in zip(*matrix, strict=True):
        edge = sorted(col)[k - 1]
        alpha = (k - sum(x < edge for x in col)) / col.count(edge)
        weights.append([alpha if x == edge else int(x < edge) for x in col])
    return fsum(
        (fsum(w) ** 2 - fsum(v * v for v in w)) / 2 for w in zip(*weights, strict=True)
    ) / (len(matrix) * comb(len(weights), 2))


def measures(x, mode):
    y = scenario.scenario(x, mode)
    require([sorted(c) for c in zip(*x)] == [sorted(c) for c in zip(*y)], mode)
    mean, cov = stats.moments(y)
    d = len(mean)
    trace = fsum(cov[j][j] for j in range(d))
    sq = fsum(v * v for row in cov for v in row)
    dim = stats.dimension(cov)
    if sq:
        close(trace**2 / sq, dim)
    else:
        require(dim is None, "zero variance")
    for j in range(d):
        close(mean[j], fmean(row[j] for row in x))
    close(cov[0][-1], fmean((row[0] - mean[0]) * (row[-1] - mean[-1]) for row in y))
    tails = {}
    for k in (3, 6, 12):
        tails[k] = scenario.tail(y, k)
        close(tails[k], fractions(y, k))
        close(tails[k], scenario.tail(y[::-1], k))
    return trace, sq, dim, tails


def matrices(only=None):
    data = defaultdict(list)
    for r in rows("shared/matrix.csv.gz"):
        t, g = int(r["t"]), r["group"]
        if only is not None and (t, g) != only:
            continue
        x = data[t, g]
        require(int(r["s"]) == t - 61 + len(x), (t, g, "month"))
        x.append([float(r[f"x{j}"]) for j in range(16)])
    require(all(len(x) == 60 for x in data.values()), "window")
    return dict(data)


def select():
    flags = defaultdict(dict)
    for r in rows("frame/features.csv.gz"):
        t, key = int(r.pop("t")), r.pop("key")
        flags[t][key] = {k: int(v) for k, v in r.items()}
    days = {int(r["t"]): r for r in rows("frame/calendar.csv")}
    require(list(days) == list(range(300, 600)), "calendar")
    ready = {}
    for r in rows("frame/timing.csv.gz"):
        s = int(r["s"])
        require(days[s + 1]["signal"] == r["end"], s)
        ready[s, r["key"]] = datetime.fromisoformat(r["available"])
    pools = table("results/sol_2/output/pools.csv", "t")
    moves = table("results/sol_2/output/changes.csv", "t", "group")
    output = {}
    for t, day in days.items():
        ref = pools.pop((str(t),))
        require(all(day[k] == v for k, v in ref.items()), t)
        if not day["cutoff"]:
            require(t not in flags and day["status"] == "NO_PANEL", t)
            continue
        stamp = datetime.fromisoformat(day["cutoff"])
        keys, alt = (pick.choose(t, flags, ready, stamp, m) for m in pick.MASKS)
        if keys is None:
            require(alt is None and day["status"] == "WARMUP", t)
            continue
        market = [k for k in keys if flags[t][k]["price2"] and flags[t][k]["bars2"]]
        counts = (
            len(keys),
            len(alt),
            len(market),
            sum(flags[t][k]["cfo"] for k in market),
        )
        require(
            counts
            == tuple(int(day[f]) for f in ("price7", "price2", "market", "full")),
            t,
        )
        groups = pick.groups(keys)
        require(day["status"] == ("READY" if groups else "THIN"), t)
        if groups:
            require(
                len(set(groups["FIRST"]) & set(groups["LAST"])) == int(day["overlap"]),
                t,
            )
        for g, items in groups.items():
            output[t, g] = items
            if (t - 1, g) in output:
                prev = output[t - 1, g]
                common = set(prev) & set(items)
                move = moves.pop((str(t), g))
                actual = (
                    len(common),
                    len(items) - len(common),
                    len(prev) - len(common),
                    sum(prev.index(k) != items.index(k) for k in common),
                )
                require(
                    actual
                    == tuple(
                        int(move[f]) for f in ("kept", "entered", "removed", "shifted")
                    ),
                    (t, g),
                )
    members = table("frame/members.csv", "t", "group", "slot")
    for (t, g), keys in output.items():
        for j, key in enumerate(keys):
            require(members.pop((str(t), g, str(j)))["key"] == key, (t, g, j))
    require(not any([pools, moves, members]), "extra key")
    return days, output


def joint():
    days, selected = select()
    matrix = matrices()
    require(
        matrix.keys()
        == selected.keys()
        == {(t, g) for t in range(425, 600) for g in pick.GROUPS},
        "panel",
    )
    tails = table("results/astra/output/tails.csv", "t", "group", "mode", "k")
    moments = table("results/sol_1/output/moments.csv", "t", "group", "mode")
    report = []
    for (t, g), x in matrix.items():
        item = {"t": t, "signal": days[t]["signal"], "group": g}
        for mode in MODES:
            trace, sq, dim, values = measures(x, mode)
            ref = moments.pop((str(t), g, mode))
            for k, v in values.items():
                close(tails.pop((str(t), g, mode, str(k)))["tail"], v)
            close(trace, ref["trace"])
            close(sq, ref["trace_square"])
            close(dim, ref["dimension"])
            if mode == "SYNC":
                item["trace"] = trace
            close(trace, item["trace"])
            item[f"tail6_{mode}"] = values[6]
            item[f"dimension_{mode}"] = dim
        report.append(item)
    require(not moments and not tails, "extra matrices")
    unique = {(str(t), k) for (t, g), keys in selected.items() for k in keys}
    presence = table("shared/presence.csv", "t", "key")
    paths = table("shared/paths.csv", "t", "key")
    events = defaultdict(list)
    for ev in rows("shared/events.csv"):
        events[ev["t"], ev["key"]].append(ev)
    require(set(events) <= set(paths) <= unique == set(presence), "key coverage")
    status = {k: holder.classify(paths.get(k), events[k]) for k in unique}
    rights = table("results/sol_3/output/holder.csv", "t", "group")
    exits = table("results/sol_4/output/attrition.csv", "t", "group")
    for r in report:
        t, g = r["t"], r["group"]
        ids = [(str(t), key) for key in selected[t, g]]
        count = Counter(status[k].lower() for k in ids)
        evs = [e for k in ids for e in events[k]]
        count.update(
            events=len(evs),
            cash_failure=sum(int(e["cash_failure"]) for e in evs),
            basis_failure=sum(int(e["basis_failure"]) for e in evs),
        )
        for field, v in rights.pop((str(t), g)).items():
            if field not in ("t", "group"):
                require(count[field] == int(v), (t, g, field))
                r[field] = count[field]
        ref = exits.pop((str(t), g))
        flags = [presence[k]["present_next"] for k in ids]
        kept, after = attrition.diagnose(
            matrix[t, g], [int(f) if f else None for f in flags]
        )
        require(int(ref["known"]) == int(kept is not None), (t, g))
        close(ref["tail_all"], r["tail6_SYNC"])
        r.update(kept=kept, tail6_kept=None)
        if kept is not None:
            require(kept == int(ref["kept"]) == 16 - int(ref["dropped"]), (t, g))
            if kept >= 2:
                r["tail6_kept"] = scenario.tail(after, 6)
                close(r["tail6_kept"], ref["tail_kept"])
            else:
                require(not ref["tail_kept"], (t, g))
        else:
            require(
                not any(ref[f] for f in ("kept", "dropped", "tail_kept")) and t == 599,
                t,
            )
    require(not rights and not exits, "extra statuses")
    info = {
        "calendar": Counter(d["status"] for d in days.values()),
        "distinct": len(unique),
        "holder": Counter(status.values()),
        "events": sum(map(len, events.values())),
        "absent_next": sum(r["present_next"] == "0" for r in presence.values()),
        "unknown_next": sum(not r["present_next"] for r in presence.values()),
    }
    for g in pick.GROUPS:
        part = [r for r in report if r["group"] == g]
        changed = [r for r in part if r["kept"] is not None and r["kept"] < 16]
        info[g] = {
            field: fmean(r[field] for r in part)
            for field in part[0]
            if field.startswith(("tail6_", "dimension_")) and field != "tail6_kept"
        }
        info[g].update(
            matrices=len(part),
            changed=len(changed),
            higher=sum(
                r["tail6_kept"] > r["tail6_SYNC"]
                for r in changed
                if r["tail6_kept"] is not None
            ),
        )
    return report, info


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", nargs="?", type=Path)
    parser.add_argument("--view", nargs=2, metavar=("T", "GROUP"))
    args = parser.parse_args()
    if args.view:
        t, g = args.view
        key = int(t), g
        x = matrices(key).get(key)
        if x is None:
            parser.error("нет закрепленной матрицы")
        print(
            json.dumps(
                {
                    m: dict(
                        zip(
                            ("trace", "trace_square", "dimension", "tails"),
                            measures(x, m),
                        )
                    )
                    for m in MODES
                },
                indent=2,
            )
        )
    else:
        if not args.out:
            parser.error("укажите каталог или --view")
        report, info = joint()
        args.out.mkdir(exist_ok=False, parents=True)
        with (args.out / "joint.csv").open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(report[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(report)
        (args.out / "summary.json").write_text(
            json.dumps(info, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
