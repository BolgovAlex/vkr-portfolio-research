"""R46 Astra - расчет по общим снимкам, только SYNTHETIC_ONLY"""

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from comparison import changes, classify, difference, evaluate, extremes, separate
from costs import MODELS, SCOPE, cube, read_inputs, require


def usd(n):
    if n is None:
        return ""
    whole, part = divmod(abs(n), 1_000_000)
    return f"{'-' if n < 0 else ''}{whole}.{part:06d}"


def calculate(config, ids, values):
    tables = {name: [] for name in ("by_case", "bounds", "walk", "vectors", "independent")}
    vectors = {}

    def record(v):
        key = tuple(v[i] for i in ids)
        if key not in vectors:
            label = f"V{len(vectors) + 1:02d}"
            vectors[key] = label
            for i in ids:
                tables["vectors"].append(dict(vector_id=label, security_id=i, case=v[i]))
        return vectors[key]

    cases = config["cases"]
    for case in cases:
        for model in MODELS:
            row = dict(case=case, model=model)
            for j, metric in enumerate(config["metrics"]):
                row[metric + "_usd"] = usd(sum(values[case, model, i][j] for i in ids))
            tables["by_case"].append(row)

    for pair in config["pairs"]:
        for j, metric in enumerate(config["metrics"]):
            key = dict(pair=pair, metric=metric)
            x, y = ({i: {s: values[s, m, i][j] for s in cases} for i in ids}
                    for m in pair.split("-"))
            d = difference(x, y)
            walk = evaluate(d, dict.fromkeys(ids, "WALK"))
            for space, (lo, lvec), (hi, hvec) in extremes(d):
                tables["bounds"].append(dict(
                    **key, space=space, min_usd=usd(lo), max_usd=usd(hi),
                    sign=classify(lo, hi), min_vector=record(lvec), max_vector=record(hvec)))
                (a, ac), (b, bc) = separate(x, y, space)
                require(a <= lo <= hi <= b and (a < lo) == bool(ac)
                        and (b > hi) == bool(bc), key)
                tables["independent"].append(dict(
                    **key, space=space, min_usd=usd(a), max_usd=usd(b), sign=classify(a, b),
                    lower_gap_usd=usd(lo - a), upper_gap_usd=usd(b - hi),
                    lower_conflicts=ac, upper_conflicts=bc))
            for change in changes(d):
                require(evaluate(d, change.vector) == change.after, key)
                tables["walk"].append(dict(
                    **key, walk_usd=usd(walk), goal=change.goal, status=change.status,
                    min_changes=change.count, best_before_usd=usd(change.before),
                    witness_usd=usd(change.after), vector_id=record(change.vector)))
    return tables


def run(root, out):
    config, raw = read_inputs(root)
    ids, values = cube(config, raw)
    tables = calculate(config, ids, values)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(**row, scope=SCOPE))
    result = dict(
        scope=SCOPE, assignment=config["assignment"], signal=config["signal"], market="US",
        securities=len(ids), uniform=len(config["cases"]), shared=len(config["cases"]) ** len(ids),
        vectors=len(tables["vectors"]) // len(ids), rows={k: len(v) for k, v in tables.items()},
        policy="STRICT", transition="STOP", submission="STOP", S09_M2="STOP",
        authorization="NOT_GRANTED", slots_not_granted=72, new_observations=0, price_reads=0,
        event_coverage="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN",
        actual_available="UNKNOWN", strategy_return_order="UNKNOWN", annual_M_risk="UNKNOWN")
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    hashes = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
              for p in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    root, destination = map(Path, sys.argv[1:])
    run(root, destination)
