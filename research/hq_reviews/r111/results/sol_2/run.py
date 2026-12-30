"""Расчет состава на дату и диагностика переходов R111."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


TASK = Path("research/hq_reviews/r111")
ROLE = Path(__file__).resolve().parent
BASE = "e4ef315845dd35e0022ed38513f1b0aadba83970"


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _truncated(t, cutoff, flags, ready, selection):
    months = selection.history(t)
    short_flags = {s: flags[s] for s in (*months, t) if s in flags}
    short_ready = {}
    if cutoff is not None:
        for s in months:
            for key in short_flags.get(s, {}):
                label = (s, key)
                moment = ready.get(label)
                if moment is not None and moment < cutoff:
                    short_ready[label] = moment
    return short_flags, short_ready


def _time_name(cell):
    return dict(t=cell["t"], month=cell["month"], management_month=cell["return_month"])


def reconstruct(dates, flags, ready, reference, frame, pick, selection):
    pools = []
    pools_by_t, groups_by_t, observed_members = {}, {}, {}
    alternatives = []
    prefix_checks = 0
    for t, day in sorted(dates.items()):
        primary = pick.state(t, dates, flags, ready, selection)
        keys = primary["keys"]
        cutoff = day["cutoff"]
        alt = selection.choose(t, flags, ready, cutoff, "price2") if cutoff is not None else None
        short_flags, short_ready = _truncated(t, cutoff, flags, ready, selection)
        if primary != pick.state(t, dates, short_flags, short_ready, selection):
            raise ValueError(f"STOP prefix/{t}/price7")
        if cutoff is not None and alt != selection.choose(t, short_flags, short_ready, cutoff, "price2"):
            raise ValueError(f"STOP prefix/{t}/price2")
        prefix_checks += 1
        row = dict.fromkeys(frame.POOL_FIELDS)
        row.update(t=t, status=primary["status"])
        chosen = selection.groups(keys)
        if keys is not None:
            if alt is None:
                raise ValueError(f"STOP alternative/{t}/history")
            pools_by_t[t] = keys
            market = [key for key in keys if flags[t][key]["price2"] and flags[t][key]["bars2"]]
            full = [key for key in market if flags[t][key]["cfo"]]
            row.update(price7=len(keys), price2=len(alt), market=len(market), full=len(full))
            price7_set, price2_set = set(keys), set(alt)
            alternatives.append(dict(t=t, price7=len(keys), price2=len(alt),
                                     extra_price2=len(price2_set - price7_set),
                                     lost_price2=len(price7_set - price2_set)))
        if chosen:
            groups_by_t[t] = chosen
            row["overlap"] = len(set(chosen["FIRST"]) & set(chosen["LAST"]))
            observed_members.update({(t, group, slot): key for group, values in chosen.items()
                                     for slot, key in enumerate(values)})
        expected = day["expected"]
        if row != expected:
            field = next(field for field in frame.POOL_FIELDS if row[field] != expected[field])
            raise ValueError(f"STOP calendar/{t}/{field}: {row[field]} != {expected[field]}")
        pools.append(row)
    if observed_members != reference:
        mismatch = next(k for k in sorted(observed_members.keys() | reference.keys())
                        if observed_members.get(k) != reference.get(k))
        raise ValueError(f"STOP members/{mismatch}")
    return pools, pools_by_t, groups_by_t, alternatives, prefix_checks


def calculate(repo):
    frame, pick, selection, diagnostics = (load(name) for name in ("inputs", "pick", "selection", "diagnostics"))
    root = repo / TASK
    source = root / "frame"
    dates = frame.calendar(source / "calendar.csv", expected=True)
    flags = frame.features(source / "features.csv.gz")
    ready = frame.timing(source / "timing.csv.gz", dates)
    members = frame.members(source / "members.csv")
    pools, pools_by_t, groups_by_t, alternatives, prefix = reconstruct(
        dates, flags, ready, members, frame, pick, selection
    )
    if not groups_by_t:
        raise ValueError("UNKNOWN ready groups")
    changes, exits, moves, spells, turnover = diagnostics.transitions(
        pools_by_t, groups_by_t, dates, flags, ready, selection
    )
    first, last = min(groups_by_t), max(groups_by_t)
    ready_months = Counter(dates[t]["return_month"][:4] for t in groups_by_t)
    most_alternative = max(alternatives, key=lambda row: row["extra_price2"])
    summary = dict(
        revision=BASE, scope="US_DEVELOPMENT_ARCHIVE",
        input_manifest_sha256=sha256((root / "sol_2.sha256").read_bytes()).hexdigest(),
        market_admission="STOP", market_result="UNKNOWN", market_years_completed=0,
        python="CPython 3.13",
        units=dict(t="monthly_signal_index", slot="zero_based", counts="keys_or_slot_occurrences"),
        checks=dict(calendar=len(pools), members=len(members), prefix=prefix),
        source=dict(feature_months=len(flags), feature_rows=sum(map(len, flags.values())), dated_labels=len(ready)),
        statuses=dict(Counter(row["status"] for row in pools)),
        identified_pools=dict(first_t=min(pools_by_t), last_t=max(pools_by_t), count=len(alternatives)),
        ready=dict(count=len(groups_by_t), first=_time_name(dates[first]), last=_time_name(dates[last]),
                   contiguous=len(groups_by_t) == last - first + 1,
                   full_management_years=[int(year) for year, months in sorted(ready_months.items()) if months == 12],
                   overlapping_signals=sum((row["overlap"] or 0) > 0 for row in pools),
                   maximum_overlap=max(row["overlap"] for row in pools if row["overlap"] is not None)),
        price2_check=dict(
            equal_feature_flags=sum(row["price7"] == row["price2"] for month in flags.values() for row in month.values()),
            same_keys=sum(row["extra_price2"] == 0 and row["lost_price2"] == 0 for row in alternatives),
            wider_dates=sum(row["price2"] > row["price7"] for row in alternatives),
            dates_with_extra=sum(row["extra_price2"] > 0 for row in alternatives),
            dates_with_lost=sum(row["lost_price2"] > 0 for row in alternatives),
            max_extra=dict(month=dates[most_alternative["t"]]["month"], **most_alternative),
        ),
        full_pool_losses=diagnostics.full_pool_losses(pools_by_t, dates, flags, ready, selection),
        transitions=turnover,
    )
    views = {name: pick.snapshot(t, group, dates, flags, ready, selection)
             for name, t, group in (("pick_425_first", 425, "FIRST"), ("pick_424_last", 424, "LAST"))}
    tables = {"pools": pools, "changes": changes, "departures": exits, "moves": moves, "tenure": spells}
    return tables, summary, views


def build(repo, output):
    tables, summary, views = calculate(repo)
    section = load("section")
    output.mkdir(parents=True)
    for name, rows in tables.items():
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    for name, record in {"summary": summary, **views}.items():
        text = json.dumps(record, ensure_ascii=False, indent=2, sort_keys=name == "summary") + "\n"
        (output / f"{name}.json").write_text(text, encoding="utf-8")
    (output / "section.md").write_text(section.render(tables, summary, views), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
