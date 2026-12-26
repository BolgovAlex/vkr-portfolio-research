"""R40 Astra, один сигнал, два прогноза и три портфеля"""
import csv
from decimal import localcontext
from fractions import Fraction as Q
import io
from itertools import combinations
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import decimal, decompose, diff, evaluate
from inputs import SIGNAL, METHODS, MODES, PIN, Snapshot, digest, forecasts, require
from portfolio import load_books


def format_value(value):
    if value is None:
        return "UNKNOWN"
    if not isinstance(value, Q):
        return value
    with localcontext() as ctx:
        ctx.prec = 60
        return format(decimal(value), ".36f").rstrip("0").rstrip(".") or "0"


def table(records):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator="\n")
    writer.writeheader()
    for row in records:
        writer.writerow({k: format_value(v) for k, v in row.items()})
    return buf.getvalue().encode()


def compare(books, weights, forecasts_by_key):
    cross, scenarios, pairs, shifts, breakdown, stopped = [], [], [], [], [], []
    coverage = []
    for mode in MODES:
        scores = {}
        for f in METHODS:
            ids, matrix = forecasts_by_key[mode, f]
            for p, book in books.items():
                key = dict(interpolation=mode, forecast=f, portfolio=p)
                score, values, missing = evaluate(book, ids, matrix)
                scores[f, p] = score
                if missing:
                    stopped.append(dict(**key, status="STOP", unknown_return=missing))
                active = {r["security_id"] for r in weights
                          if r["portfolio"] == p and r["active"] == "True"}
                coverage.append(dict(**key, active=len(active), matched=len(active.intersection(ids)),
                                     absent="|".join(sorted(active.difference(ids))),
                                     extra="|".join(sorted(set(ids) - active)),
                                     status="STOP" if missing else "PASS"))
                cross.append(dict(**key, expected_log_bp=score,
                                  below_one=None if missing else sum(g < 1 for g in values)))
                scenarios.extend(dict(**key, scenario=i, multiplier=g, below_one=int(g < 1))
                                 for i, g in enumerate(values, 1))
            for start, end in combinations(books, 2):
                pairs.append(dict(interpolation=mode, forecast=f, from_portfolio=start,
                                  to_portfolio=end, difference_bp=diff(scores[f, end], scores[f, start])))
        shifts.extend(dict(interpolation=mode, portfolio=p, B_minus_H_bp=diff(scores["B", p], scores["H", p]))
                      for p in books)
        breakdown.extend(decompose(mode, scores))
    return {"cross": cross, "scenarios": scenarios, "pairs": pairs, "forecast_changes": shifts,
            "decomposition": breakdown, "coverage": coverage}, stopped


def run(root, out):
    require(root == Path(__file__).resolve().parents[5] and not out.exists(), "paths")
    source = Snapshot(root)
    matrices, checks = forecasts(root, source)
    books, summaries, weights = load_books(source)
    tables, stopped = compare(books, weights, matrices)
    tables.update(books=summaries, weights=weights, matrices=checks)
    files = {name+".csv": table(data) for name, data in tables.items() if data}
    result = dict(status="STOP" if stopped else "PASS", stopped=stopped, signal=SIGNAL,
                  base=source.spec["base"], inputs_sha256=PIN, scope="US_CONDITIONAL_MARK",
                  counts={k: len(v) for k, v in tables.items()},
                  output_sha256={k: digest(v) for k, v in files.items()},
                  assumption="Full changes at signal marks for weights only, zero residual return",
                  fee_rate="0.0003", log_precision=60, probability="1/60", horizon="MONTHLY",
                  authorization="NOT_GRANTED", slots_not_granted=72, submission="STOP", trading="STOP",
                  transition="STOP", fe="STOP", actual_execution="UNKNOWN", depth="UNKNOWN",
                  actual_credit="UNKNOWN", available_cash="UNKNOWN", ml_benefit="UNKNOWN",
                  new_searches=0, new_trades=0, annual_risk="NOT_RUN")
    out.mkdir()
    for name, data in files.items():
        (out/name).write_bytes(data)
    (out/"result.json").write_text(json.dumps(result, sort_keys=True, indent=2)+"\n", encoding="utf-8")
    print(result["status"], result["counts"])


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
