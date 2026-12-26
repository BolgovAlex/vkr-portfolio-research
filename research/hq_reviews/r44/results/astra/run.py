"""R44 Astra, воспроизводимые доказательства на тестовых ценах"""
import csv
from fractions import Fraction as Q
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nav import METRICS, SCOPE, extrema, metric, reconcile, require
from source import HERE, K, PIN, SIGNAL, checked, controls, digest, positions, synthetic


def calculate(data):
    opening = controls(data)
    for m in opening:
        require(reconcile(None, None, None, "STRICT")["status"] == opening[m][0]["transition"] == "STOP",
                "strict stop")
    books, domains = positions(data, opening)
    cases = synthetic(data[HERE+"inputs/synthetic.csv"], domains)
    limits, vectors, details = extrema(books, domains)
    bounds = [dict(metric=k, minimum_usd=lo, maximum_usd=hi, scope=SCOPE) for k, (lo, hi) in limits.items()]
    witnesses = [dict(metric=k, edge=edge, security_id=s, close_cents=p, scope=SCOPE)
                 for (k, edge), v in vectors.items() for s, p in v.items()]
    valuations, checks = [], []

    def evaluate(label, vector):
        values = {}
        for m, book in books.items():
            key = {f: opening[m][0][f] for f in K}
            for mode in ("KEEP", "PLAN_CLOSE"):
                out = reconcile(book, domains, vector, mode)
                nav = out["nav_by_balance_usd"]
                require(values.setdefault(m, nav) == nav, "FE affects NAV")
                valuations.append(dict(**key, vector=label, mode=mode, **out))
        observed = {k: metric(k, values) for k in METRICS}
        for name, value in observed.items():
            lo, hi = limits[name]
            require(lo <= value <= hi, "outside bounds")
            checks.append(dict(vector=label, metric=name, value_usd=value, above_min_usd=value-lo,
                               below_max_usd=hi-value, scope=SCOPE))
        return observed

    for case, vector in cases.items():
        evaluate(case, vector)
    for (name, edge), vector in vectors.items():
        observed = evaluate(name+"_"+edge, vector)
        require(observed[name] == limits[name][int(edge == "MAX")], "unattained edge")
    return dict(bounds=bounds, witnesses=witnesses, contributions=details, valuations=valuations, checks=checks)


def decimal(value):
    if not isinstance(value, Q):
        return value
    n = value*10**6
    require(n.denominator == 1, "USD precision")
    whole, part = divmod(abs(n.numerator), 10**6)
    return (("-" if n < 0 else "")+f"{whole}.{part:06d}").rstrip("0").rstrip(".")


def encode(records):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator="\n")
    writer.writeheader()
    for r in records:
        writer.writerow({k: decimal(v) for k, v in r.items()})
    return buf.getvalue().encode()


def run(root, out):
    require(not out.exists() and root == Path(__file__).resolve().parents[5], "paths")
    spec, data = checked(root)
    tables = calculate(data)
    files = {name+".csv": encode(records) for name, records in tables.items()}
    result = dict(base=spec["base"], inputs_sha256=PIN, signal=SIGNAL, scope=SCOPE, status="PASS",
                  rows={p: len(t) for p, t in tables.items()}, output_sha256={p: digest(v) for p, v in files.items()},
                  synthetic_vectors=5, witness_vectors=12, issues=19, commission="0.0003",
                  nav_identity="PASS", fe_invariance="PASS", strict="STOP", strict_price_reads=0,
                  authorization="NOT_GRANTED", slots_not_granted=72, submission="STOP", trading="STOP",
                  transition="STOP", fe="STOP", actual_execution="UNKNOWN", actual_depth="UNKNOWN",
                  actual_credit="UNKNOWN", actual_available="UNKNOWN", realized="UNKNOWN",
                  annual_risk="NOT_RUN", new_trades=0, new_searches=0)
    out.mkdir()
    for name, raw in files.items():
        (out/name).write_bytes(raw)
    (out/"result.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(SCOPE, result["status"], result["rows"])


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
