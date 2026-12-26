"""R54 Astra, расчет из корня репозитория в новую папку"""

import csv
import json
import sys
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from source import METHODS, MODELS, PAIRS, SCOPE, coefficients, prepare, read_inputs
from space import analyze, labels, masks, rank


def prefix_bounds(forms, n):
    for method in METHODS:
        for tick in range(n + 1):
            prefix = (1 << tick) - 1
            for pair in PAIRS:
                form = forms[method, pair]
                lo = hi = prefix
                for i in range(tick, n):
                    if form.delta[i] < 0:
                        lo |= 1 << i
                    if form.delta[i] > 0:
                        hi |= 1 << i
                yield dict(method=method, tick=tick, pair=pair, min_micro=form.value(lo),
                           min_mask=lo, max_micro=form.value(hi), max_mask=hi)


def witnesses(ids, forms, out):
    """Все минимальные расхождения и достаточные одиночные поправки этого опыта"""
    n = len(ids)
    sizes = [r["k"] for r in out["changes"] if r["order_changes"]]
    selected = {0, (1 << n) - 1}
    if sizes:
        for k in (min(sizes), max(sizes)):
            for mask in masks(n, k):
                orders = {rank(*(forms[m, key].value(mask) for key in MODELS)) for m in METHODS}
                if len(orders) > 1:
                    selected.add(mask)
    for row in out["guarantees"]:
        selected.add(row["first_mask"])
        t = row["prefix_tick"]
        if t:
            selected.add((1 << t) - 1)
            prev = next(r for r in out["prefix"]
                        if r["method"] == row["method"] and r["tick"] == t - 1)
            selected.add(prev[row["goal"] + "_first_counterexample"])
    for row in out["prefix_bounds"]:
        if row["tick"] == 0:
            selected.update((row["min_mask"], row["max_mask"]))
    selected.update(masks(n, 1))
    for mask in sorted(selected, key=lambda x: (x.bit_count(), labels(ids, x))):
        for method in METHODS:
            h, b, m = (forms[method, key].value(mask) for key in MODELS)
            yield dict(k=mask.bit_count(), mask=mask, security_ids=labels(ids, mask),
                       method=method, order=rank(h, b, m), H_micro=h, B_micro=b, M_micro=m,
                       BH_micro=b - h, HM_micro=h - m, BM_micro=b - m)


def calculate(root):
    ids, forms, balances = prepare(read_inputs(root))
    result = analyze(ids, forms)
    result["base"] = balances
    result["affine"] = coefficients(ids, forms, MODELS)
    result["pair_affine"] = coefficients(ids, forms, PAIRS)
    result["prefix_bounds"] = list(prefix_bounds(forms, len(ids)))
    result["witnesses"] = list(witnesses(ids, forms, result))
    return result


def summary(data):
    changes = data["changes"]
    status = dict(strict="STOP", transition="STOP", submission="STOP", authorization="NOT_GRANTED",
                  market_price="UNKNOWN", actual_availability_time="UNKNOWN", execution="UNKNOWN",
                  credit="UNKNOWN", spendable_cash="UNKNOWN", market_completeness="UNKNOWN",
                  annual_risk="UNKNOWN")
    result: dict = dict(scope=SCOPE, session="S", market="US", policy="PLAN_CLOSE",
                        same_nav_with="KEEP", status=status, masks=sum(r["masks"] for r in changes))
    for goal in ("leader", "order"):
        key = goal + "_changes"
        changed = [r for r in changes if r[key]]
        result[key] = dict(count=sum(r[key] for r in changed),
                           sizes=[r["k"] for r in changed],
                           min_k=changed[0]["k"] if changed else None,
                           first_mask=changed[0]["first_" + goal + "_mask"] if changed else None)
    return result


def write_csv(path, rows):
    fields = ["scope", "policy"] + [f for f in rows[0] if f != "policy"]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(dict(scope=SCOPE, policy="PLAN_CLOSE") | row)


def run(root, dest):
    from plot import chart
    data = calculate(root)
    figure = chart(data)
    dest.mkdir(parents=True, exist_ok=False)
    for name, rows in data.items():
        write_csv(dest / (name + ".csv"), rows)
    (dest / "summary.json").write_text(json.dumps(summary(data), indent=2) + "\n", encoding="utf-8")
    (dest / "limits.svg").write_text(figure, encoding="utf-8")
    hashes = [f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(dest.iterdir())]
    (dest / "sha256.txt").write_text("".join(hashes), encoding="utf-8")


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
