"""Independently verify the committed rounded table against rational ledger arithmetic."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from fractions import Fraction as F
import gzip
from itertools import accumulate
import json
from pathlib import Path

from run import HERE, books, read_inputs


MONEY = ("origin_nav_usd", "terminal_nav_usd", "minimum_nav_usd",
         "fees_after_origin_usd", "turnover_after_origin_usd")
NUMERIC = ("terminal_loss", "starting_floor_loss", "maximum_drawdown")


def ratios(row, dates, ledger):
    a = dates.index(row["origin"])
    b = dates.index(row["terminal"])
    assert b - a == int(row["sessions"])
    path = [F(record["nav_usd"]) for record in ledger["daily_common"][a:b + 1]]
    chronology = tuple(dates[a:b + 1])
    assert tuple(item["date"] for item in ledger["daily_common"][a:b + 1]) == chronology
    low = min(path)
    drawdown_each = [1 - mark / high for mark, high in zip(path, accumulate(path, max))]
    dd = max(drawdown_each)
    fills = [r for r in ledger["fills_common"] if row["origin"] < r[0] <= row["terminal"]]
    return (
        (path[0], path[-1], low, sum(F(r[-1]) for r in fills), sum(abs(F(r[2]) * F(r[3])) for r in fills)),
        (1 - path[-1] / path[0], 1 - low / path[0], dd),
        chronology[path.index(low)], chronology[drawdown_each.index(dd)], len(fills),
    )


def independently_measure(row, tape, profiles):
    ledger = tape["methods"][row["method"]][row["arm"]]
    dates = [day["date"] for day in ledger["daily_common"]]
    values, losses, low, trough, fills = ratios(row, dates, ledger)
    assert tuple(F(row[k]) for k in MONEY) == values
    assert row["minimum_nav_date"] == low and row["drawdown_trough"] == trough
    assert int(row["fills_after_origin"]) == fills
    assert all(abs(F(row[n]) - v) <= F(1, 2 * 10 ** 12) for n, v in zip(NUMERIC, losses))
    terminal, floor, dd = losses
    for name, profile in profiles.items():
        assert (row[f"terminal_exceeds_{name}"] == "True") == (terminal > F(profile["annual_loss_limit"]))
        assert (row[f"floor_touched_{name}"] == "True") == (floor >= F(profile["annual_loss_limit"]))
        assert (row[f"drawdown_exceeds_{name}"] == "True") == (dd > F(profile["drawdown_limit"]))
    return losses


def audit(rows, tapes, profiles):
    seen, grouped = set(), defaultdict(dict)
    for row in rows:
        key = tuple(row[k] for k in ("tape", "method", "arm", "origin", "terminal", "sessions"))
        assert key not in seen
        seen.add(key)
        losses = independently_measure(row, tapes[row["tape"]], profiles)
        group = grouped[key[:3]]
        group[key[3:]] = losses
    return grouped


def contrast(summary, first, second):
    assert first.keys() == second.keys() and len(first) == summary["windows"]
    for i, measure in enumerate(NUMERIC):
        ordered = Counter((a[i] > second[k][i]) - (a[i] < second[k][i]) for k, a in first.items())
        reported = summary["metrics"][measure]
        assert tuple(ordered[j] for j in (-1, 0, 1)) == tuple(
            reported[k] for k in ("joint_lower_loss", "equal_loss", "joint_higher_loss")
        )


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--repository", type=Path, required=True)
    p.add_argument("--inputs", type=Path, default=HERE / "inputs")
    args = p.parse_args()
    values, _ = read_inputs(args.repository, args.inputs)
    tapes, profiles = books(values), values["profiles"]["profiles"]
    with gzip.open(HERE / "windows.csv.gz", "rt") as f:
        rows = tuple(csv.DictReader(f))
    summary = json.loads((HERE / "summary.json").read_bytes())
    groups = audit(rows, tapes, profiles)
    with open(HERE / "year_end_sensitivity.csv") as f:
        sensitivity = audit(tuple(csv.DictReader(f)), tapes, profiles)
    assert len(rows) == 3032 and len(groups) == 22
    assert all({key: value for key, value in group.items() if key[-1] == "252"} == groups[index]
               for index, group in sensitivity.items())
    assert sum(len(group) - len(groups[index]) for index, group in sensitivity.items()) == 10
    for tape, s in summary["tapes"].items():
        for method, data in s["methods"].items():
            joint = groups[(tape, method, "joint_h45")]
            for control, reported in data["paired_contrasts"].items():
                contrast(reported, joint, groups[(tape, method, control)])
            if "after_calibration" in data:
                late = data["after_calibration"]
                control = groups[(tape, method, late["selected_control"])]
                cut = lambda entries: {k: v for k, v in entries.items() if k[0] >= late["origin_cutoff"]}
                contrast(late["selected_paired_contrast"], cut(joint), cut(control))
    for tape, expected in (("H51", 1), ("H53", 1)):
        dates = sorted({(row["origin"], row["terminal"]) for row in rows if row["tape"] == tape})
        best = {}
        for left, right in sorted(dates, key=lambda key: key[1]):
            best[right] = 1 + max((value for end, value in best.items() if end <= left), default=0)
        assert max(best.values()) == expected == summary["tapes"][tape]["maximum_disjoint_windows"]
    for name, count in summary["iid_illustration_minimum_for_95pct_upper_var_bound"].items():
        alpha = F(profiles[name]["var_confidence"])
        assert alpha ** count <= F(".05") < alpha ** (count - 1)
    print("Verified 3,032 rolling rows, 10 calendar-year controls, paired directions, and window counts.")


if __name__ == "__main__":
    main()
