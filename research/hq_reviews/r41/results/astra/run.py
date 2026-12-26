"""R41 Astra - интервалы первого нуля на опубликованных множителях"""
import csv
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
import io
import json
from itertools import product
from math import floor, prod
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bounds import Comparison, EPS, MICRO, fixed, require, sign
from inputs import MODES, PAIRS, PIN, SIGNAL, books, checked, digest, samples


def initial_bp(case):
    # Только сверка исходной разности штаба, знаки получаем из точных произведений
    ratio = Q(prod(case.left), prod(case.right))
    with localcontext() as ctx:
        ctx.prec = 80
        return (D(ratio.numerator)/D(ratio.denominator)).ln()*10000/len(case.left)


def solve(key, case, cap, full, reference):
    baseline = initial_bp(case)
    require(abs(Q(baseline) - Q(reference)) <= Q(1, 10**30)
            and sign(case.gap(Q(0))) == sign(Q(reference)), "R40 spread")
    bracket = case.bracket()
    tests = dict(zero=Q(0), cap=cap, limit=full)
    low = high = "UNKNOWN"
    status = "NO_ADVANTAGE"
    if bracket is not None:
        a, b = bracket
        require(0 <= a <= b and b-a <= MICRO and case.gap(a) >= 0 >= case.gap(b), "bracket")
        low, high = fixed(a, 12), fixed(b, 12)
        tests.update(lower=a, upper=b)
        status = "PASS"
    proof = {point: case.witness(x) for point, x in tests.items()}
    if any(w["rounding"] != "PASS" for w in proof.values()):
        status = "ROUNDING_UNKNOWN"
    line = dict(**key, lower_usd=low, upper_usd=high, sign_zero=proof["zero"]["sign"],
                sign_cap=proof["cap"]["sign"], sign_limit=proof["limit"]["sign"], status=status)
    witnesses = [dict(**key, point=point, **w) for point, w in proof.items()]
    audit = dict(**key, reference_bp=reference, printed_inputs_bp=format(baseline, ".40f"),
                 min_left_at_limit=fixed(min(case.left)-EPS-full/(case.nav-EPS), 16, floor),
                 baseline_check="PASS")
    return line, witnesses, audit


def encode(records):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode()


def run(root, out):
    require(not out.exists() and root == Path(__file__).resolve().parents[5], "paths")
    spec, data = checked(root)
    series, forecasts = samples(data)
    amounts, costs = books(data)
    lines, proof, audit = [], [], []
    for mode, forecast, pair in product(MODES, "HB", PAIRS):
        left, right = pair.split("-")
        nav, cap, full = amounts[left]
        case = Comparison(series[mode, forecast, left], series[mode, forecast, right], nav)
        reference = forecasts[mode, forecast][PAIRS[pair]]
        key = dict(interpolation=mode, forecast=forecast, pair=pair)
        row, witnesses, note = solve(key, case, cap, full, reference)
        lines.append(row)
        proof.extend(witnesses)
        audit.append(note)

    tables = {"breakeven.csv": lines, "proof.csv": proof, "losses.csv": costs, "baseline.csv": audit}
    files = {path: encode(records) for path, records in tables.items()}
    result = dict(base=spec["base"], inputs_sha256=PIN, scope="US_CONDITIONAL_FIXED_SHARES",
                  signal=SIGNAL, status="PASS" if all(r["status"] == "PASS" for r in lines) else "CHECK_ROWS",
                  rows={p: len(t) for p, t in tables.items()}, output_sha256={p: digest(v) for p, v in files.items()},
                  scenarios=720, probability="1/60", left_shift="loss_usd / nav_before_usd",
                  cap_rate="0.001", fee_rate="0.0003", multiplier_error="1e-36", nav_error_usd="1e-36",
                  additional_commission=False, authorization="NOT_GRANTED", slots_not_granted=72,
                  submission="STOP", trading="STOP", transition="STOP", fe="STOP",
                  actual_execution="UNKNOWN", actual_depth="UNKNOWN", actual_credit="UNKNOWN",
                  spendable_cash="UNKNOWN", realized="UNKNOWN", ml_benefit="UNKNOWN",
                  annual_risk="NOT_RUN", new_trades=0, new_searches=0)
    out.mkdir()
    for path, raw in files.items():
        (out/path).write_bytes(raw)
    (out/"result.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(result["status"], result["rows"])


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
