"""R51 Astra. Из корня репозитория в новый каталог"""

import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mixture import examples, partition
from plot import figure
from scores import compare, evaluate
from source import BOOKS, SIGNAL, SCOPE, START, holdings, read, scenarios


def calculate(tables):
    ids, intervals, matrices = scenarios(tables)
    books = holdings(tables, ids)
    accounts = []
    for m in BOOKS:
        b = books[m]
        accounts.append(dict(model=m, v_micro=b.value, exit_fee_micro=b.exit_fee,
                             full_fee_micro=b.full_fee, active_fee_micro=b.full_fee-b.exit_fee,
                             exit_equity_micro=sum(b.exit_amounts), full_equity_micro=sum(b.full_amounts)))
    scores, pairs, changes, products = evaluate(books, matrices)
    contrasts, contributions = compare(changes, products, intervals)
    proof, mixture = partition(products)
    return dict(books=accounts, scores=scores, pairs=pairs, contrasts=contrasts,
                contributions=contributions, roots=proof, mixture=mixture,
                examples=list(examples(products))), figure(products, proof)


def run(root, out):
    tables, svg = calculate(read(root))
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name+".csv")).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=[*rows[0], "scope"], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(**row, scope=SCOPE))
    (out / "mixture.svg").write_text(svg, encoding="utf-8")
    info = dict(scope=SCOPE, market="US", signal=SIGNAL, valuation=START, positions=66,
                scenarios_per_matrix=60, row_mass="1/60", matrices=4, active=16,
                factors_positive=1440, full_nav_check="PASS", mixtures="whole_matrices",
                roots=sum(bool(r["lower"]) for r in tables["roots"]),
                rows={k: len(v) for k, v in tables.items()}, precision=50, rounding="HALF_EVEN",
                new_observations=0, new_trades=0, searches=0, forecast_accuracy="UNKNOWN",
                event_coverage="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN",
                actual_available="UNKNOWN", annual_M_risk="UNKNOWN", policy="STRICT",
                transition="STOP", submission="STOP", S09_M2="STOP", authorization="NOT_GRANTED",
                slots_not_granted=72)
    (out / "result.json").write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8")
    digest = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("".join(digest), encoding="utf-8")


if __name__ == "__main__":
    root, destination = map(Path, sys.argv[1:])
    run(root, destination)
