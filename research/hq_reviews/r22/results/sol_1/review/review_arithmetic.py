"""Независимая точная проверка переданных весов Марковица без поиска."""

from bisect import bisect_right
from collections import Counter
import csv
from fractions import Fraction as Q
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys


CASES = ("separate/exact", "separate/binary64", "once/exact", "once/binary64")
FEE, TOP, CAP = Q(3, 10000), Q(1, 10), Q(4, 5)
KN = (0., .05, .5, .95, 1.)
DATES = ("2019-12-31", "2020-01-31")
FILES = {"state.csv", "holdings.csv", "marks.csv", "forecast.json"}


def dot(left, right):
    return sum((a * b for a, b in zip(left, right, strict=True)), Q(0))


def rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, strict=True))


def interpolate(rank, quantiles, once):
    low, med, high = map(float, quantiles)
    values = (max(-1., low - (med - low) / 6), low, med, high, high + (high - med) / 6)
    k = bisect_right(KN, rank) - 1
    if KN[k] == rank:
        return values[k]
    slope = (values[k + 1] - values[k]) / (KN[k + 1] - KN[k])
    delta = rank - KN[k]
    return float(Q(slope) * Q(delta) + Q(values[k])) if once else slope * delta + values[k]


def law(document, once):
    quantiles = document["forecasts"]["history"]
    binary = [[interpolate(rank, quantile, once) for rank, quantile in zip(row, quantiles, strict=True)]
              for row in document["ranks"]]
    digest = sha256(b"".join(struct.pack("<d", value) for row in binary for value in row)).hexdigest()
    scenarios = [tuple(map(Q, row)) for row in binary]
    assert len(scenarios) == 60 and Q(document["weight"]) == Q(1, 60), "mass"
    columns = tuple(zip(*scenarios, strict=True))
    mean = [sum(col) / 60 for col in columns]
    centered = [tuple(x - avg for x in col) for col, avg in zip(columns, mean, strict=True)]
    covariance = [[dot(a, b) / 60 for b in centered] for a in centered]
    return scenarios, mean, covariance, digest


def ldl_pivots(covariance):
    n = len(covariance)
    diagonal = []
    lower = [[Q(0)] * n for _ in range(n)]
    for i in range(n):
        for j in range(i):
            lower[i][j] = (covariance[i][j] - sum(lower[i][k] * lower[j][k] * diagonal[k]
                                                   for k in range(j))) / diagonal[j]
        diagonal.append(covariance[i][i] - sum(lower[i][k] ** 2 * diagonal[k] for k in range(i)))
        assert diagonal[-1] > 0, ("strict convexity", i)
    return diagonal


def evidence(record, names, current, scenario_law):
    scenarios, mean, cov, digest = scenario_law
    assert record["matrix_sha256"] == digest, "matrix hash"
    labels = record["labels"]
    assert set(labels) == set(names)
    proof = record["proof"]
    assert proof["status"] == "CERTIFIED" and not proof["errors"]
    pos = proof["positions"]
    assert set(pos) == set(current)
    assert all(Q(pos[sid]["current"]) == current[sid] for sid in current), "current exposure"
    all_weights = {sid: Q(pos[sid]["weight"]) for sid in current}
    weights = [all_weights[sid] for sid in names]
    exits = set(current) - set(names)
    assert all(all_weights[sid] == 0 and pos[sid]["classification"] == "exit" for sid in exits)
    expected_exit_turnover = sum(current[sid] for sid in exits)
    assert expected_exit_turnover == Q(proof["exit_turnover"])
    assert all(Q(pos[sid]["exit_turnover"]) == current[sid] for sid in exits)
    turnover = sum(abs(all_weights[sid] - current[sid]) for sid in current)
    assert turnover == Q(proof["turnover"])
    capital = 1 - FEE * turnover
    assert capital > 0 and capital == Q(proof["capital"])
    gross_min = min(capital + dot(row, weights) for row in scenarios)
    assert gross_min >= Q(1, 10**9) and gross_min == Q(proof["gross_min"])
    common = Q(proof["risk_multiplier"])
    upper = [Q(pos[sid]["name_multiplier"]) for sid in names]
    common_slack = CAP * capital - sum(weights)
    assert common_slack >= 0 and common_slack == Q(proof["total_slack"])
    assert (common_slack == 0) == record["risky_active"] and common * common_slack == 0 and common >= 0
    width = FEE * (1 + CAP * common + TOP * sum(upper))
    assert width == Q(proof["half_width"]) and width > 0
    strict_holds = set()
    for i, sid in enumerate(names):
        held, weight, multiplier, label = current[sid], weights[i], upper[i], labels[sid]
        result = pos[sid]
        assert result["face_label"] == label
        slack = TOP * capital - weight
        assert weight >= 0 and slack >= 0 and multiplier >= 0 and multiplier * slack == 0, (sid, "primal/dual")
        assert (slack == 0) == label.startswith("top_") and Q(result["upper_slack"]) == slack
        gradient = mean[i] - 3 * dot(cov[i], weights)
        residual = gradient - common - multiplier
        assert (Q(result["gradient"]), Q(result["residual"])) == (gradient, residual)
        if label == "hold":
            hold_slack = width - abs(residual)
            assert weight == held > 0 and hold_slack >= 0
            assert Q(result["hold_slack"]) == hold_slack and Q(result["subgradient"]) * width == residual
            assert (Q(result["hold_slack_left"]), Q(result["hold_slack_right"])) == (width + residual, width - residual)
            assert result["classification"] == ("hold_interior" if hold_slack > 0 else "hold_boundary")
            if hold_slack > 0:
                strict_holds.add(sid)
        elif label == "zero":
            sign = -1 if held else 1
            lower = width * sign - residual
            assert weight == 0 and lower >= 0 and Q(result["lower_multiplier"]) == lower
            assert Q(result["subgradient"]) == sign and result["classification"] == "zero"
        else:
            assert label in {"buy", "sell", "top_buy", "top_sell"}
            direction = label.split("_")[-1]
            sign = 1 if direction == "buy" else -1
            assert weight > 0 and sign * (weight - held) > 0
            assert residual == sign * width and Q(result["subgradient"]) == sign
            assert result["classification"] == direction
    pivots = ldl_pivots(cov)
    assert proof["positive_covariance_pivots"] == len(names)
    assert Q(proof["minimum_covariance_pivot"]) == min(pivots)
    moving = sum(label not in {"hold", "zero"} for label in labels.values())
    tight = sum(label.startswith("top_") for label in labels.values()) + int(record["risky_active"])
    assert proof["system_dimension"] == moving + tight
    return all_weights, strict_holds


def check_state(source, result, day):
    assert {file.name for file in source.iterdir()} == FILES
    state, = rows(source / "state.csv")
    assert (state["model"], state["signal"]) == ("M", day)
    marks = rows(source / "marks.csv")
    holdings = rows(source / "holdings.csv")
    nav = Q(state["nav_usd"])
    shares = {row["security_id"]: int(row["held_shares"]) for row in holdings}
    prices = {row["security_id"]: Q(row["mark_usd"]) for row in holdings}
    assert len(shares) == len(holdings) and len(marks) == len({row["security_id"] for row in marks})
    assert all((row["model"], row["signal"]) == ("M", day) for row in holdings)
    assert all(row["signal"] == day for row in marks)
    assert all(prices[row["security_id"]] == Q(row["mark_usd"]) for row in marks if row["security_id"] in shares)
    assert nav == sum(Q(state[key]) for key in ("settled_usd", "unsettled_usd", "rights_usd")) + sum(
        shares[sid] * prices[sid] for sid in shares)
    exact = {sid: qty * prices[sid] / nav for sid, qty in shares.items()}
    rounded = {sid: Q(float(weight)) for sid, weight in exact.items()}
    doc = json.loads((source / "forecast.json").read_bytes())
    names = doc["ids"]
    assert names == [row["security_id"] for row in marks if row["active"] == "1"] and set(names) <= set(shares)
    assert doc["signal"] == day and doc["last_train_exit"] < day
    assert all(a < b < c < day for a, b, c in doc["intervals"])
    report = json.loads((result / "certificates.json").read_bytes())
    assert (report["model"], report["signal"], report["status"]) == ("M", day, "PASS")
    cases = report["cases"]
    assert set(cases) == set(CASES)
    certificates = {}
    for interpolation, once in (("separate", False), ("once", True)):
        scenario_law = law(doc, once)
        for representation, current in (("exact", exact), ("binary64", rounded)):
            name = interpolation + "/" + representation
            certificates[name] = evidence(cases[name], names, current, scenario_law)
    targets = {}
    by_key_lots = {}
    for sid, held in shares.items():
        lots = [int(certificates[case][0][sid] * nav // prices[sid]) for case in CASES]
        by_key_lots[sid] = lots
        if all(sid in strict_holds for _, strict_holds in certificates.values()):
            assert held > 0
            assert all(certificates[case][0][sid] == exact[sid] for case in CASES[::2])
            targets["M", day, sid] = "HOLD", held
        else:
            assert len(set(lots)) == 1, (sid, lots)
            targets["M", day, sid] = "CELL", lots[0]
    saved = rows(result / "targets.csv")
    actual = {(row["model"], row["signal"], row["security_id"]): (row["rule_status"], int(row["target_shares"]))
              for row in saved}
    assert len(saved) == len(actual) and targets == actual
    counts = Counter(status for status, _ in targets.values())
    print(f"PASS M {day} independent primal/dual KKT 4/4, holdings {len(shares)}, exits {len(shares) - len(names)}, "
          f"HOLD {counts['HOLD']}, CELL {counts['CELL']}")
    for (_, _, sid), (status, target) in sorted(targets.items()):
        if status == "HOLD":
            print(f"HOLD {day} {sid} {target} mechanical {by_key_lots[sid]}")
    return len(targets), counts


def main():
    source, result = map(Path, sys.argv[1:])
    count, statuses = 0, Counter()
    for day in DATES:
        folder = "M_" + day
        observed, kinds = check_state(source / folder, result / folder, day)
        count += observed
        statuses.update(kinds)
    print(f"PASS independent proof arithmetic, 8 KKT, {count} targets, "
          f"{statuses['HOLD']} HOLD, {statuses['CELL']} CELL, searches 0")


if __name__ == "__main__":
    main()
