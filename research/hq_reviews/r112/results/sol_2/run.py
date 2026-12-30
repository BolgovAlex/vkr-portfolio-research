"""Сводка попарных различий без пересчета сценариев R112."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations
import json
from pathlib import Path


ROLE = Path(__file__).resolve().parent
BASE = "a0c04a8bc9978f63d00a3e11e673275a54c4836a"
K = 6


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _scan(frame, api):
    cases = []
    slots = list(combinations(range(api.WIDTH), 2))
    for t in range(api.FIRST_T, api.LAST_T + 1):
        for group in api.GROUPS:
            left, right = slots[0]
            standard = api.forecast(frame, t, group, K, left, right)
            try:
                points = [frame.thresholds[t, group, K, index] for index in range(api.WIDTH)]
            except KeyError as error:
                raise ValueError(f"UNKNOWN thresholds/{t}/{group}") from error
            if len({point.key for point in points}) != api.WIDTH or len({point[1:3] for point in points}) != 1:
                raise ValueError(f"STOP thresholds/{t}/{group}/identity")
            equal = higher = lower = 0
            maximum = -1
            winners = []
            for i, j in slots:
                answer = standard if (i, j) == (left, right) else api.forecast(frame, t, group, K, i, j)
                counts = frame.pairs[t, group, K, i, j]
                difference = counts["SYNC"] - counts["IND"]
                equal += int(difference == 0)
                higher += int(difference > 0)
                lower += int(difference < 0)
                absolute = abs(difference)
                if absolute > maximum:
                    maximum, winners = absolute, []
                if absolute == maximum:
                    winners.append((answer, difference))
            cases.append(dict(t=t, group=group, signal=standard["signal"], keys=tuple(point.key for point in points),
                              first_pair=standard, checked_pairs=len(slots), equal=equal, sync_higher=higher,
                              sync_lower=lower, max_abs_numerator=maximum, winners=winners))
    return cases


def _witness(answer, numerator, outcomes, api):
    result = api.evaluated(answer, outcomes)
    return dict(
        i=answer["i"], j=answer["j"], key_i=answer["key_i"], key_j=answer["key_j"],
        sync=answer["prob"]["SYNC"], ind=answer["prob"]["IND"], delta_numerator=numerator,
        delta=numerator / api.DENOMINATOR, **result,
    )


def _attach(cases, outcomes, api):
    examples, differences = [], []
    group_maximum = {group: max(c["max_abs_numerator"] for c in cases if c["group"] == group)
                     for group in api.GROUPS}
    maxima = []
    coverage = Counter()
    for case in cases:
        t, group = case["t"], case["group"]
        records = [outcomes.get((t, key)) for key in case["keys"]]
        known = sum(point is not None and point.value is not None for point in records)
        known_pairs = known * (known - 1) // 2
        coverage[group] += known_pairs
        example = case["first_pair"]
        value = api.evaluated(example, outcomes)
        examples.append(dict(t=t, group=group, i=example["i"], j=example["j"], known_pairs=known_pairs,
                             sync=example["prob"]["SYNC"], ind=example["prob"]["IND"], pair=value["pair"],
                             absolute=value["absolute"]))
        winner, numerator = case["winners"][0]
        record = {field: case[field] for field in ("t", "group", "signal", "checked_pairs", "equal", "sync_higher",
                                                  "sync_lower", "max_abs_numerator")}
        differences.append(dict(**record, known_pairs=known_pairs, tied_pairs=len(case["winners"]),
                                max_abs_diff=case["max_abs_numerator"] / api.DENOMINATOR,
                                **_witness(winner, numerator, outcomes, api)))
        if case["max_abs_numerator"] == group_maximum[group]:
            maxima.extend(dict(t=t, group=group, signal=case["signal"], **_witness(answer, delta, outcomes, api))
                          for answer, delta in case["winners"])
    return examples, differences, maxima, coverage


def _by_group(differences, maxima, coverage, frame, api):
    report = {}
    for group in api.GROUPS:
        rows = [row for row in differences if row["group"] == group]
        top = [row for row in maxima if row["group"] == group]
        checked = sum(row["checked_pairs"] for row in rows)
        equal = sum(row["equal"] for row in rows)
        max_abs = max(row["max_abs_numerator"] for row in rows)
        matched = coverage[group]
        report[group] = dict(
            dates=len(rows), checked_pairs=checked, known_pairs=matched, unknown_pairs=checked - matched,
            threshold_hit_counts=dict(Counter(point.hits for key, point in frame.thresholds.items() if key[1] == group)),
            independent_numerators=dict(Counter(pair["IND"] for key, pair in frame.pairs.items() if key[1] == group)),
            equal=equal, equal_share=equal / checked,
            sync_higher=sum(row["sync_higher"] for row in rows),
            sync_lower=sum(row["sync_lower"] for row in rows),
            dates_with_any_difference=sum(row["equal"] < row["checked_pairs"] for row in rows),
            max_abs_numerator=max_abs, max_abs_diff=max_abs / api.DENOMINATOR,
            maximum_dates=len({row["t"] for row in top}), maximum_pairs=len(top),
            maximum_pairs_known=sum(row["pair"] is not None for row in top),
            maximum_joint_events=sum(row["pair"] == 1 for row in top),
            first_maximum=top[0],
        )
    return report


def calculate(repo):
    api = load("lookup")
    frame = api.read_frame(repo, k=K)
    cases = _scan(frame, api)
    outcomes = api.read_outcomes(repo)
    selected = {(case["t"], key) for case in cases for key in case["keys"]}
    if outcomes.keys() - selected:
        raise ValueError("STOP в исходах есть ключи вне закрепленных срезов")
    outcome_states = Counter(outcomes.get(index, api.Outcome(None, "NO_ROW")).state for index in selected)
    examples, differences, maxima, coverage = _attach(cases, outcomes, api)
    example = dict(cases[0]["first_pair"])
    checked = dict(example, result=api.evaluated(example, outcomes))
    manifest = repo / api.TASK / "sol_2.sha256"
    summary = dict(
        revision=BASE, scope="US_DEVELOPMENT_ARCHIVE", python="CPython 3.13", k=K,
        input_manifest_sha256=sha256(manifest.read_bytes()).hexdigest(),
        probability_denominator=api.DENOMINATOR,
        units=dict(probability="fraction", return_change="fraction", gap_numerator=f"1/{api.DENOMINATOR}"),
        market_admission="STOP", market_result="UNKNOWN",
        inputs=dict(eligible_signals=api.LAST_T - api.FIRST_T + 1, cases=len(cases), unique_keys=len(selected),
                    outcome_states=dict(outcome_states), terminal_t=api.LAST_T),
        groups=_by_group(differences, maxima, coverage, frame, api),
        example=dict(forecast=example, evaluation=checked["result"]),
    )
    tables = {"examples": examples, "differences": differences, "maxima": maxima}
    views = {"forecast_425_first": example, "evaluate_425_first": checked}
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
    for name, contents in {"summary": summary, **views}.items():
        encoded = json.dumps(contents, ensure_ascii=False, indent=2, sort_keys=name == "summary") + "\n"
        (output / f"{name}.json").write_text(encoded, encoding="utf-8")
    (output / "section.md").write_text(section.render(summary), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.repo, args.output)
