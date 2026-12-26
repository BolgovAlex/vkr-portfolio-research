"""R45 Astra, проверка условий без запроса следующих целей"""
import csv
from fractions import Fraction as Q
import io
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pairs import compare_pairs, transfers
from source import MICRO, PIN, SIGNAL, SCOPE, checked, digest, opening, reference
from staircase import Request, Staircase, require


def examples():
    # Только искусственная доступная касса на момент тестового решения
    result = []
    ladder = Staircase({"X": Request(0, 1, 100)})
    for name, a, b in (("CROSS", "1.00", "1.01"), ("SAME", "0.99", "1.00")):
        left, right = Q(a), Q(b)
        x, y = (ladder.package(c)["X"] for c in (left, right))
        require((x == y) == ladder.equivalent(left, right) == (name == "SAME"), "example")
        result.append(dict(example=name, held=0, target=1, limit_cents=100, threshold_usd=ladder.full,
                           nav_a_usd=right, cash_a_usd=left, rights_a_usd=right-left, buy_a=x,
                           nav_b_usd=right, cash_b_usd=right, rights_b_usd=Q(0), buy_b=y,
                           same_package="YES" if x == y else "NO", scope=SCOPE))
    return result


def decimal(v):
    if not isinstance(v, Q):
        return v
    n = v*MICRO
    require(n.denominator == 1, "decimal USD")
    whole, part = divmod(abs(n.numerator), MICRO)
    return (("-" if n < 0 else "")+f"{whole}.{part:06d}").rstrip("0").rstrip(".")


def encode(records):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator="\n")
    writer.writeheader()
    for r in records:
        writer.writerow({k: decimal(v) for k, v in r.items()})
    return buf.getvalue().encode()


def calculate(data):
    pre, accounts = opening(data)
    old = reference(data, pre, accounts)
    views, audit = transfers(data, pre, accounts)
    pairs = compare_pairs(data, pre, accounts, views)
    return dict(equivalence=pairs, r43_cells=old, fe_keys=audit, examples=examples())


def run(root, out):
    require(not out.exists() and root == Path(__file__).resolve().parents[5], "paths")
    spec, data = checked(root)
    tables = calculate(data)
    files = {name+".csv": encode(records) for name, records in tables.items()}
    pairs = tables["equivalence"]
    result = dict(base=spec["base"], inputs_sha256=PIN, signal=SIGNAL, scope="PREPARATION_ONLY",
                  status="PASS", market="US", policy="STRICT", kit_files=11, synthetic_controls=3,
                  rows={p: len(t) for p, t in tables.items()}, output_sha256={p: digest(v) for p, v in files.items()},
                  equal_nav=sum(r["nav_gap_usd"] == 0 for r in pairs),
                  equal_cash=sum(r["cash_gap_usd"] == 0 for r in pairs),
                  different_state=sum(r["full_state_equal"] == "NO" for r in pairs),
                  next_orders_unknown=sum(r["next_orders"] == "UNKNOWN" for r in pairs),
                  event_coverage="UNKNOWN", authorization="NOT_GRANTED", slots_not_granted=72,
                  submission="STOP", trading="STOP", transition="STOP", fe="STOP", price_reads=0,
                  actual_credit="UNKNOWN", actual_available="UNKNOWN", next_targets="UNKNOWN",
                  next_signal_cash="UNKNOWN", annual_risk="NOT_RUN", new_observations=0, new_trades=0, new_searches=0)
    out.mkdir()
    for name, raw in files.items():
        (out/name).write_bytes(raw)
    (out/"result.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(result["status"], result["rows"])


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
