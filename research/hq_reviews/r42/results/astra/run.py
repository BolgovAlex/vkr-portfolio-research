"""R42 Astra, знаки при одной глубине и двух потерях"""
from collections import Counter
import csv
import io
from itertools import product
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inputs import BOOKS, MODES, PAIRS, PIN, checked, digest, grid, samples
from signs import LABELS, Product, compare, require, reversal, runs, units


def one_group(points, left, right, products):
    old, new = [], []
    unchanged = products[right].at(0)
    for losses in points:
        a = products[left].at(losses[left])
        b = products[right].at(losses[right])
        old.append(compare(a, unchanged))
        new.append(compare(a, b))
    return old, new


def check_reference(ref, a, b):
    # Ранее опубликованные концы интервала R41, правая книга остается по MARK
    mark = b.at(0)
    require(compare(a.at(0), mark) == "POS"
            and compare(a.at(units(ref["lower_usd"])), mark) == "POS"
            and compare(a.at(units(ref["upper_usd"])), mark) == "NEG"
            and compare(a.at(units(ref["cap_usd"])), mark) == ref["sign_cap"], "R41 bracket")


def pair_tables(key, groups, products, ref, tables):
    left, right = key["pair"].split("-")
    check_reference(ref, products[left], products[right])
    cap = units(ref["cap_usd"])
    old_counts, new_counts, outcomes, control = Counter(), Counter(), Counter(), Counter()
    for (sid, side), points in groups.items():
        fields = dict(**key, security_id=sid, trade_side=side)
        old, new = one_group(points, left, right, products)
        require(old[-1] == new[-1] == "POS", "full depth")
        status = reversal(old, new)
        outcomes[status] += 1
        old_counts.update(old)
        new_counts.update(new)
        if points[0][left]:
            eligible = [s for s, row in zip(old, points, strict=True) if row[left] <= cap]
            control.update(lines=1, reversed=int("NEG" in old), reversed_with_cap=int("NEG" in eligible),
                           unknown=int("UNKNOWN" in old), unknown_with_cap=int("UNKNOWN" in eligible))
        tables["sign_runs"].extend(runs(fields, new))
        tables["one_sided_runs"].extend(runs(fields, old))
        tables["issues"].append(dict(**fields, depths=len(points), left_order=int(points[0][left] > 0),
                                     right_order=int(points[0][right] > 0),
                                     one_sided_neg=old.count("NEG"), common_neg=new.count("NEG"),
                                     changed=sum(x != y for x, y in zip(old, new, strict=True)),
                                     reversal=status))
    require(all(int(ref[k]) == control[k] for k in
                ("lines", "reversed", "reversed_with_cap", "unknown", "unknown_with_cap")), "R41 counts")
    require(sum(new_counts.values()) == 1681 and sum(outcomes.values()) == 19, "coverage")
    tables["summary"].append(dict(**key, left_orders=control["lines"], r41_reversed=control["reversed"],
                                  r41_reversed_with_cap=control["reversed_with_cap"], r41_check="PASS",
                                  persists=outcomes["PERSISTS"], disappears=outcomes["DISAPPEARS"],
                                  no_reversal=outcomes["NO_REVERSAL"], unknown_issues=outcomes["UNKNOWN"],
                                  one_sided_neg=old_counts["NEG"],
                                  **{s.lower(): new_counts[s] for s in LABELS}))


def encode(records):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, list(records[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return buf.getvalue().encode()


def run(root, out):
    require(not out.exists() and root == Path(__file__).resolve().parents[5], "paths")
    spec, data = checked(root)
    groups = grid(data)
    series, nav, refs = samples(data)
    tables = {name: [] for name in ("sign_runs", "one_sided_runs", "issues", "summary")}
    for mode, forecast in product(MODES, "HB"):
        products = {p: Product(series[mode, forecast, p], nav[p]) for p in BOOKS}
        for pair in PAIRS:
            key = dict(interpolation=mode, forecast=forecast, pair=pair)
            pair_tables(key, groups, products, refs[mode, forecast, pair], tables)
    totals = {s: sum(r[s.lower()] for r in tables["summary"]) for s in LABELS}
    require(sum(totals.values()) == 20172, "total points")
    files = {name+".csv": encode(records) for name, records in tables.items()}
    result = dict(base=spec["base"], inputs_sha256=PIN, signal="2020-02-28",
                  scope="US_CONDITIONAL_COMMON_DEPTH", status="UNKNOWN" if totals["UNKNOWN"] else "PASS",
                  signs=totals, points_per_comparison=1681, scenarios=720, weights="1/60",
                  rows={p: len(t) for p, t in tables.items()}, output_sha256={p: digest(v) for p, v in files.items()},
                  multiplier_error="1e-36", nav_error_usd="1e-36", additional_commission=False,
                  authorization="NOT_GRANTED", slots_not_granted=72, submission="STOP", trading="STOP",
                  transition="STOP", fe="STOP", actual_execution="UNKNOWN", actual_depth="UNKNOWN",
                  actual_credit="UNKNOWN", spendable_cash="UNKNOWN", realized="UNKNOWN", ml_benefit="UNKNOWN",
                  annual_risk="NOT_RUN", new_trades=0, new_searches=0)
    out.mkdir()
    for name, raw in files.items():
        (out/name).write_bytes(raw)
    (out/"result.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n", encoding="utf-8")
    print(result["status"], totals, result["rows"])


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
