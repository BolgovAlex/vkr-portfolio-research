"""R130. Сначала состав на сигнале, затем независимые исходы и условные количества"""

import csv
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r129.results.sol_2.api import QUOTE, lots
from r129.results.sol_3.api import SessionCalendar
from r130 import feed
from r130.results.astra import api as astra
from r130.results.sol_1 import api as history_api
from r130.results.sol_2.api import budget
from r130.results.sol_3.api import calendar
from r130.results.sol_4.api import score

LATE = "2010-07-30"
MODES = ("CORE", "V16", "C16", "J16")
LIMITS = (36, 48, 60)


def check(valid, *message):
    if not valid:
        raise ValueError(message)


def table(name, *fields):
    result = {}
    with (HERE.parent / "results" / (name + ".csv")).open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            key = tuple(r[k] for k in fields)
            check(key not in result, name, key)
            result[key] = r
    return result


def refs():
    return (
        table("astra/output/windows", "signal", "sample"),
        table("sol_1/output/months", "signal", "sample", "threshold"),
        table("sol_2/output/dates", "day", "mode", "capital"),
        table("sol_3/output/calendar", "signal", "mode"),
        table("sol_4/output/months", "start", "mode", "variant"),
    )


def support_all(signal, past, cache):
    astra.calendar(signal, past)
    current = astra.screen(signal["members"], "values")[0]
    for pair in past:
        d = pair["day"]
        if d not in cache:
            keep = astra.screen(pair["rows"], "features")[0]
            cache[d] = {s: astra.observed(pair, keep, s) for s in feed.SAMPLES}
    return {
        s: astra.result(current, tuple(cache[p["day"]][s] for p in past))
        for s in feed.SAMPLES
    }


def decide(signal, past, cache, index, end):
    d = signal["day"]
    chosen = {m: feed.select(signal, m) for m in MODES[:-1]}
    supports = support_all(signal, past, cache[0])
    days, order, masks, _ = history_api.prepare(signal, past, cache[1])
    check(order[:16] == chosen["V16"], d, "order")
    rows = []
    for sample, b in supports.items():
        ref = index[0][d, sample]
        check(
            ref["end"] == end
            and int(ref["good"]) == b["good"]
            and int(ref["usable"]) == sum(b["counts"]),
            d,
            sample,
            "B",
        )
        if d == feed.FIRST:
            check(b == astra.support(signal, past, sample), sample, "support")
        for minimum in LIMITS:
            p = history_api.select_panel(days, order, masks[sample], minimum)
            if d == feed.FIRST:
                check(
                    p == history_api.panel(signal, past, sample, minimum),
                    sample,
                    "panel",
                )
            j, v = p["selected"], chosen["V16"]
            h, base = len(p["common"]), len(p["baseline"])
            check(set(j + v) <= set(b["current"]), d, "features")
            ref = index[1][d, sample, str(minimum)]
            check(
                ref["end"] == end
                and (len(v), base, len(j), h)
                == tuple(
                    int(ref[k])
                    for k in ("v16_count", "v16_common", "j16_count", "j16_common")
                ),
                d,
                sample,
                minimum,
                "H/M",
            )
            if sample == "EARLY" and minimum == 36:
                chosen["J16"] = j
            for name, keys, common in (("V16", v, base), ("J16", j, h)):
                enough = len(keys) >= 8 and common >= minimum
                rows.append(
                    dict(
                        signal=d,
                        end=end,
                        sample=sample,
                        minimum=minimum,
                        mode=name,
                        count=len(keys),
                        common=common,
                        good=b["good"],
                        hm=enough,
                        both=enough and b["ready"],
                        strict_b=enough and b["good"] == 60,
                    )
                )
    return {m: feed.shares(signal, keys) for m, keys in chosen.items()}, rows


def gap(signal, frame, outcome, missing, entries):
    d, e = signal["day"], frame["day"]
    paths = defaultdict(list)
    for r in frame["nominal"]:
        if (
            r["anchor"] == d
            and r["kind"] == "path"
            and frame["span"][1] < r["date"] <= e
        ):
            paths[r["security_id"]].append(r)
    counts = Counter()
    for key in missing:
        row = outcome["rows"][key]
        counts[entries[key]["reason"]] += 1
        counts["has_change"] += any(x is not None for x in row["values"].values())
        sid = signal["members"][key]["cusip"]
        counts["later_same_anchor"] += bool(sid) and any(
            x["quote"] == QUOTE
            and x["price"]
            and F(str(x["price"])) > 0
            and not x["basis_failure"]
            for x in paths[sid]
        )
    return counts


def contrast(w, missing, series, outcome, exact):
    if exact is None or not any(w.values()):
        return None
    diff = sum(
        (w[k] * F(str(outcome["rows"][k]["values"][series])) for k in missing), F()
    )
    retained = sum(
        (
            a * F(str(outcome["rows"][k]["values"][series]))
            for k, a in w.items()
            if a and k not in missing
        ),
        F(),
    )
    check(exact == retained + diff, "contribution")
    return diff, exact * retained < 0


def observation(
    signal, mode, w, frame, following, cal, outcome, index, counts, costs, contrasts
):
    start, end = signal["day"], frame["day"]
    n = sum(v > 0 for v in w.values())
    book = budget(signal, w, frame, 100000)
    q = book["quantities"]
    missing = {k for k in q if q[k] is None}
    positive = sum(v is not None and v > 0 for v in q.values())
    check(
        sum(book[k] for k in ("cash", "unpriced", "rounding", "whole")) == 1
        and sum(w[k] for k in missing) == book["unpriced"],
        mode,
        start,
        "budget",
    )
    rights = calendar(signal, q, frame, following, cal)
    check(
        rights["positive"] == positive and rights["missing"] == len(missing),
        mode,
        start,
        "rights",
    )
    value = score(signal, w, outcome)
    check(value["known"] + value["unknown"] == sum(w.values()), mode, start, "weights")
    if mode != "J16":
        from_row = index[2][start, mode, "100000"]
        check(
            from_row["end"] == end
            and int(from_row["unpriced_count"]) == len(missing)
            and int(from_row["positive"]) == positive
            and int(from_row["selected"]) == n
            and (from_row["s04"] == "True") == (start >= LATE),
            mode,
            start,
            "counts",
        )
    if mode in ("V16", "C16"):
        old = index[3][start, mode]
        check(
            old["end"] == end and all(rights[k] == int(old[k]) for k in rights),
            mode,
            start,
            "calendar",
        )
    if mode in ("CORE", "V16"):
        old = index[4][start, mode, "SWITCH"]
        check(
            old["end"] == end
            and old["series"] == value["series"]
            and F(old["unknown_weight"]) == value["unknown"],
            mode,
            start,
            "score",
        )
    if start >= LATE:
        counts.update(selected=n, missing=len(missing), positive=positive)
        counts.update(gap(signal, frame, outcome, missing, lots(signal, w, frame)))
        for k in ("cash", "whole", "unpriced", "rounding"):
            costs[k].append(book[k])
        effect = contrast(w, missing, value["series"], outcome, value["exact"])
        if effect is not None:
            contrasts.append(effect)
    return dict(
        signal=start,
        end=end,
        mode=mode,
        n=n,
        cap=n >= 8,
        missing=len(missing),
        positive=positive,
        prices=n > 0 and not missing,
        whole=n > 0 and n == positive,
        exact=n > 0 and value["exact"] is not None,
        series=value["series"],
        shared_edge=following is not None,
        **{k: v for k, v in rights.items() if k not in ("positive", "missing")},
    )


def coverage(rows, term):
    flags = [bool(r[term]) for r in rows]
    annual = Counter()
    best = run = 0
    start = end = first = gap_day = None
    for i, (row, ok) in enumerate(zip(rows, flags, strict=True)):
        day = row["end"]
        if ok:
            annual[day[:4]] += 1
            first = first or day
            run += 1
            if run > best:
                best, start, end = run, rows[i - run + 1]["end"], day
        else:
            run = 0
            gap_day = gap_day or day
    return dict(
        months=sum(flags),
        first=first,
        first_gap=gap_day,
        longest=best,
        start=start,
        end=end,
        years=[y for y, n in annual.items() if n == 12],
    )


def effects(contrasts):
    changes = [100 * value for value, _ in contrasts]
    return dict(
        months=len(changes),
        mean_pp=round(float(mean(changes)), 8) if len(changes) >= 12 else None,
        abs_pp=round(float(mean(map(abs, changes))), 8) if len(changes) >= 12 else None,
        over_one_pp=sum(abs(x) > 1 for x in changes),
        flips=sum(b for _, b in contrasts),
    )


def save(file, rows):
    with file.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(dest, root):
    dest.mkdir()
    index, cache = refs(), ({}, {})
    cal = SessionCalendar(feed.sessions(feed.END))
    accounts = iter(feed.accounts(root))
    results = iter(feed.outcomes(root))
    reports, diagnostics = [], []
    counts, costs, diff = (
        defaultdict(Counter),
        defaultdict(lambda: defaultdict(list)),
        defaultdict(list),
    )
    following = None
    for (signal, past), start, end in zip(
        feed.windows(root), feed.DAYS, feed.CALENDAR[1:], strict=True
    ):
        check(signal["day"] == start, start)
        plans, joint = decide(signal, past, cache, index, end)
        frame = following if following is not None else next(accounts)
        following = next(accounts, None)
        outcome = next(results)
        check(
            start == frame["start"] == outcome["start"]
            and end == frame["day"] == outcome["day"],
            start,
            "edges",
        )
        record = {
            m: observation(
                signal,
                m,
                w,
                frame,
                following,
                cal,
                outcome,
                index,
                counts[m],
                costs[m],
                diff[m],
            )
            for m, w in plans.items()
        }
        for entry in joint:
            if entry["sample"] == "EARLY" and entry["minimum"] == 36:
                m = entry["mode"]
                row = record[m]
                row["inputs"] = entry["both"]
                row["paired"] = row["inputs"] and row["exact"]
                row["paired_whole"] = row["paired"] and row["whole"]
                row["paired_calendar"] = (
                    row["paired_whole"]
                    and row["shared_edge"]
                    and not row["unknown"]
                    and not row["unresolved"]
                )
        diagnostics.extend(joint)
        for row in record.values():
            for col in ("inputs", "paired", "paired_whole", "paired_calendar"):
                row.setdefault(col, "")
            reports.append(row)
    check(
        following is None
        and next(results, None) is None
        and len(reports) == 1200
        and len(diagnostics) == 5400,
        "rows",
    )
    summary = {"gates": {}, "modes": {}}
    for group in feed.SAMPLES:
        for limit in LIMITS:
            for mode in ("V16", "J16"):
                selected = [
                    r
                    for r in diagnostics
                    if (r["sample"], r["minimum"], r["mode"]) == (group, limit, mode)
                ]
                summary["gates"][f"{group}_{limit}_{mode}"] = {
                    k: coverage(selected, k) for k in ("hm", "both", "strict_b")
                }
    for mode in MODES:
        rows = [r for r in reports if r["mode"] == mode]
        flags = ["cap", "exact", "prices", "whole"]
        if mode in ("V16", "J16"):
            flags += ["inputs", "paired", "paired_whole", "paired_calendar"]
        late = {k: round(float(mean(values)), 10) for k, values in costs[mode].items()}
        check(len(costs[mode]["cash"]) == 137, mode, "S04")
        summary["modes"][mode] = dict(
            coverage={k: coverage(rows, k) for k in flags},
            late=late,
            counts=dict(counts[mode]),
            impact=effects(diff[mode]),
        )
    c = summary["modes"]["CORE"]
    reference = json.loads(
        (HERE.parents[1] / "r129/acceptance/output/summary.json").read_text()
    )["modes"]["CORE"]
    check(
        all(c["late"][k] == reference[k] for k in ("rounding", "whole", "unpriced")),
        "R129",
    )
    save(dest / "access.csv", diagnostics)
    save(dest / "joint.csv", reports)
    (dest / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
