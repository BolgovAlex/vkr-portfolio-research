"""Сверка пяти модулей на одних и тех же акциях и сессиях"""

import csv
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
SHARED = PROJECT / "shared"


def module(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    lib = importlib.util.module_from_spec(spec)
    sys.modules[name] = lib
    spec.loader.exec_module(lib)
    return lib


rules = module("rules", PROJECT / "rules.py")
units, seams, values, cash, prices = [
    module(role + "_api", PROJECT / "results" / role / "api.py")
    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
]


def number(value):
    return Fraction(value) if value else None


def display(value):
    return "UNKNOWN" if value is None else str(value)


def check(test, why):
    if not test:
        raise ValueError(why)


def reconcile(rows, source, decision, patch, events, prior):
    step = units.advance(rows, events, prior)
    after = step["factor_after"]
    quote = prices.explain(rows, source)
    use = values.carry(rows, patch, after is not None)
    check(
        quote["execution_allowed"] is False and quote["reason"] == decision["reason"],
        "цена или исполнение",
    )
    for field, flag in (("main", "usable"), ("cta_first", "usable_cta")):
        mark = number(decision[field])
        check(
            quote[field] == use[field] == mark
            and use[flag] == (mark is not None and after is not None),
            "расхождение оценки",
        )
    seam = seams.seam(rows, patch) if len(rows) == 2 else None
    if seam:
        check(
            seam["common"] == use["main"] and seam["cta_first"] == use["cta_first"],
            "переход",
        )
    right = cash.entitlement(events, prior) if events else None
    if right is not None:
        check(
            right["free_delta"] == 0 and right["new_right"] in (None, 0),
            "права и деньги",
        )
    return step, use, seam, right


def compare(delta, bp):
    return int(abs(delta) > Fraction(1, 100)), int(abs(bp) > 1), int(abs(bp) > 10)


def classify(known, price):
    return ("KNOWN" if known else "UNKNOWN") + (
        "_MARK" if price is not None else "_NO_MARK"
    )


def inputs():
    events = defaultdict(list)
    for event in rules.records(SHARED / "events.csv.gz"):
        events[rules.key(event)].append(event)
    patches = {}
    with (SHARED / "overlay.csv").open(encoding="utf-8", newline="") as stream:
        for record in csv.DictReader(stream, strict=True):
            k = rules.key(record)
            check(k not in patches, "повтор поправки")
            patches[k] = record
    return events, patches


def run(dest):
    events, patches = inputs()
    counts = Counter()
    path_units = {}
    state = {}
    roots = defaultdict(Counter)
    last = None
    detail = []
    for rows, source, decision in rules.sessions(SHARED):
        date, i = k = rules.key(rows[0])
        if date != last:
            counts["sessions"] += 1
            last = date
        day = counts["sessions"]
        if i not in state or state[i][0] + 1 != day:
            prior, root = 1, None
            counts["segments"] += 1
        else:
            _, prior, root = state[i]
        e = events.pop(k, [])
        patch = patches.pop(k, None)
        step, use, seam, right = reconcile(rows, source, decision, patch, e, prior)
        after = step["factor_after"]
        if prior is not None and after is None:
            root = date
        state[i] = day, after, root
        if root:
            group = roots[i, root]
            group["sessions"] += 1
            group["priced"] += int(use["main"] is not None)
            group["price_missing"] += int(use["main"] is None)
        counts["keys"] += 1
        counts["rows"] += len(rows)
        counts["events"] += len(e)
        counts["reasons_" + decision["reason"]] += 1
        if step["split"] is None:
            counts["ambiguous"] += 1
        if step["split"] not in (1, None):
            counts["splits"] += 1
        old = {r["old"] for r in rows if r["old"]}
        if not old:
            counts["initially_empty"] += 1
        if len(old) > 1:
            counts["conflicts"] += 1
        old_ready = len(old) == 1 and after is not None
        counts["old_unusable"] += int(not old_ready)
        for field, flag in (("main", "usable"), ("cta_first", "usable_cta")):
            counts[field + "_" + classify(after is not None, use[field])] += 1
            counts[field + "_gains"] += int(not old_ready and use[flag])
            counts[field + "_losses"] += int(old_ready and not use[flag])
            if not old and use[field] is not None:
                counts[field + "_new"] += 1
                counts[field + "_new_usable"] += int(use[flag])
        if seam:
            counts["shared"] += 1
            counts["shared_unusable"] += int(not use["usable"])
            if seam["delta"] is not None:
                counts["comparable"] += 1
                for threshold, n in zip(
                    ("over_cent", "over_1bp", "over_10bp"),
                    compare(seam["delta"], seam["bp"]),
                ):
                    counts[threshold] += n
        for row in rows:
            key = i, row["signal"]
            before = path_units.get(key, 1)
            local = (
                None
                if before is None or step["split"] is None
                else before * step["split"]
            )
            path_units[key] = local
            if local is not None and row["factor"]:
                check(local == Fraction(row["factor"]), "несовпадение количества")
            for field in ("main", "cta_first"):
                before_ok = bool(row["old"]) and local is not None
                now_ok = use[field] is not None and local is not None
                counts[field + "_rows_new"] += int(
                    not row["old"] and use[field] is not None
                )
                counts[field + "_rows_gained"] += int(not before_ok and now_ok)
                counts[field + "_rows_lost"] += int(before_ok and not now_ok)
                counts[field + "_rows_ready"] += int(now_ok)
        if e:
            for event in cash.economic_events(e):
                counts["unique_events"] += 1
                if event.kind != "dividends":
                    continue
                counts["dividends"] += 1
                counts["dividends_corrected"] += int(event.corrected)
                counts["unknown_rate"] += int(right["rate"] is None)
                counts["unknown_right"] += int(right["old_right"] is None)
                counts["open_after_window"] += int(right["due"] == "AFTER_WINDOW")
                if event.corrected:
                    counts["corrected_right_known"] += int(
                        right["old_right"] is not None
                    )
                if seam:
                    counts["shared_dividends"] += 1
        if patch or e:
            detail.append(
                [
                    i,
                    date,
                    len(rows),
                    decision["reason"],
                    display(use["main"]),
                    display(use["cta_first"]),
                    display(prior),
                    display(step["split"]),
                    display(after),
                    root or "",
                    int(use["usable"]),
                    int(use["usable_cta"]),
                    *(
                        display(right[f])
                        if right and any(v["kind"] == "dividends" for v in e)
                        else ""
                        for f in ("rate", "due", "old_right", "new_right", "free_delta")
                    ),
                ]
            )
    check(not events and not patches, "несвязанные наблюдения")
    counts["paths"] = len(path_units)
    counts["issues"] = len(state)
    counts["roots"] = len(roots)
    counts["roots_priced"] = sum(bool(g["priced"]) for g in roots.values())
    counts["roots_80pct"] = 0
    n = 0
    ordered = sorted(roots.items(), key=lambda x: (-x[1]["priced"], x[0][1], x[0][0]))
    for _, g in ordered:
        if n * 5 >= 4 * counts["main_UNKNOWN_MARK"]:
            break
        n += g["priced"]
        counts["roots_80pct"] += 1
    counts["priced_in_group"] = n
    dest.mkdir(parents=True, exist_ok=True)
    for name, header, body in (
        (
            "material",
            "issue date paths reason main cta_first before split after first_unknown usable usable_cta rate due old_right new_right free_delta",
            detail,
        ),
        (
            "unit_gaps",
            "issue first_unknown sessions priced price_missing",
            [
                [i, d, g["sessions"], g["priced"], g["price_missing"]]
                for (i, d), g in ordered
            ],
        ),
    ):
        with (dest / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(header.split())
            w.writerows(body)
    (dest / "summary.json").write_text(
        json.dumps(counts, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
