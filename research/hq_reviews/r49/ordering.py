"""Влияние сроков и сокращения покупок на знак разности NAV в примере R48"""
import csv
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
INPUT = HQ/"r48/inputs"
sys.path.insert(0, str(INPUT.parent))
from allocate import allocate

BOOKS = "HBM"
PAY = "PLAN", "DELAY_ALL"
RULES = "FLOOR", "REMAINDER"
SCENARIOS = [(p, r) for p in PAY for r in RULES]
PAIRS = ("H", "B"), ("H", "M"), ("B", "M")
SCOPE = "FIXED_R21_SIZE"
N = 1 << 14


def require(ok, *where):
    if not ok:
        raise ValueError("STOP", *where)


def micro(value):
    exact = 1_000_000 * Fraction(value)
    require(exact.denominator == 1, value)
    return int(exact)


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def write(path, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def load():
    for line in (INPUT/"handoff.sha256").read_text().splitlines():
        digest, name = line.split()
        require(sha256((ROOT/name).read_bytes()).hexdigest() == digest, name)
    daily = HQ/"r21/results/sol_2/output/expected_daily.csv"
    pinned = {r["path"]: r["sha256"] for r in read(INPUT/"kit.csv")}
    require(sha256(daily.read_bytes()).hexdigest() == pinned[daily.relative_to(ROOT).as_posix()], daily)
    nav = {r["book"]: micro(r["archive_nav_usd"]) for r in read(daily)
           if r["date"] == "2020-02-03"}
    cash = {(r["model"], r["payout"]): 100_000_000_000 - micro(r["debit1_usd"]) + micro(r["paid_usd"])
            for r in read(INPUT/"headroom.csv")}
    shocks = sorted(read(INPUT/"shocks.csv"), key=lambda r: int(r["bit"]))
    require([int(r["bit"]) for r in shocks] == list(range(14)), "bits")
    buys = read(INPUT/"buys.csv")
    prices = {(r["model"], r["security_id"]): int(r["close_cents"]) for r in read(INPUT/"valuation.csv")}
    require(len(buys) == len(prices) == 20 and len(cash) == 6 and set(nav) == set(BOOKS), "keys")
    return nav, cash, shocks, buys, prices


def table(m, cash, shocks, buys, prices):
    orders = [(r["security_id"], int(r["quantity"]), int(r["limit_cents"]))
              for r in buys if r["model"] == m]
    full = sum(q*prices[m, s]*3 for s, q, _ in orders)
    loss = [0]
    for r in shocks:
        extra = (int(r["limit_cents"])-int(r["archive_cents"]))*int(r[m+"_qty"])*10003
        loss.extend([x+extra for x in loss])
    require(cash[m, PAY[0]] >= cash[m, PAY[1]] >= max(loss), m)
    savings = {}
    for d in set(loss):
        amounts = []
        for p, r in SCENARIOS:
            size = allocate(cash[m, p]-d, orders, r)
            amounts.append(sum((q-size[s])*prices[m, s]*3 for s, q, _ in orders))
        require(0 <= min(amounts) <= max(amounts) == amounts[2] <= full, m, d)
        savings[d] = amounts
    return full, loss, savings


def pair(a, b, nav, data):
    fee_a, loss_a, saved_a = data[a]
    fee_b, loss_b, saved_b = data[b]
    initial = nav[a]-nav[b]
    require(initial != 0, a, b)
    counts, records = Counter(), {}

    def best(name, score, i, j=None):
        if name not in records or records[name][0] < score:
            records[name] = score, mask, i, j

    for mask in range(N):
        da, db = loss_a[mask], loss_b[mask]
        x, y = saved_a[da], saved_b[db]
        before = initial-da+db
        diffs = [before+l-r for l, r in zip(x, y)]
        low, high = min(diffs), max(diffs)
        for key, left, right in (("full", before-fee_b, before+fee_a),
                                 ("floor", before-y[2], before+x[2]),
                                 ("exact", low, high)):
            require(left <= low <= high <= right, a, b, mask, key)
            flag = "strict" if left*right > 0 else "edge" if left*right == 0 else "cross"
            counts[key+"_"+flag] += 1
        counts["same_all"] += all(d*initial > 0 for d in diffs)
        counts["opposite_all"] += all(d*initial < 0 for d in diffs)
        counts["tie_some"] += 0 in diffs
        for label, edges in (("rule", ((0, 1), (2, 3))), ("pay", ((0, 2), (1, 3)))):
            counts[label+"_flip"] += any(diffs[i]*diffs[j] < 0 for i, j in edges)
            counts[label+"_touch"] += any((diffs[i] == 0) != (diffs[j] == 0) for i, j in edges)
            for i, j in edges:
                best(label, abs(diffs[j]-diffs[i]), i, j)
                if diffs[i]*diffs[j] < 0:
                    best(label+"_flip", abs(diffs[j]-diffs[i]), i, j)
        for i, d in enumerate(diffs):
            best("closest", -abs(d), i)
            if d*initial < 0:
                best("reverse", -mask.bit_count(), i)
        best("spread", high-low, diffs.index(low), diffs.index(high))

    label = a+"-"+b
    result = dict(pair=label, masks=N, archive_micro=initial)
    for k in ("full", "floor", "exact"):
        for suffix in ("strict", "edge", "cross"):
            result[k+"_"+suffix] = counts[k+"_"+suffix]
    for k in ("same_all", "opposite_all", "tie_some", "rule_flip", "pay_flip", "rule_touch", "pay_touch"):
        result[k] = counts[k]
    result["other"] = N-counts["same_all"]-counts["opposite_all"]
    require(result["other"] == N-counts["exact_strict"], label, "partition")
    for k in ("closest", "rule", "pay", "spread"):
        result[k+"_micro"] = abs(records[k][0])
    result["min_reverse_issues"] = -records["reverse"][0] if "reverse" in records else "NA"
    result["scope"] = SCOPE
    witness = []
    for key, (_, mask, i, j) in records.items():
        da, db = loss_a[mask], loss_b[mask]
        for n in ((i,) if j is None else (i, j)):
            p, r = SCENARIOS[n]
            sa, sb = saved_a[da][n], saved_b[db][n]
            witness.append(dict(pair=label, criterion=key, mask=mask, payout=p, rule=r,
                                archive_micro=initial, extra_a_micro=da, extra_b_micro=db,
                                refund_a_micro=sa, refund_b_micro=sb,
                                nav_gap_micro=initial-da+db+sa-sb, scope=SCOPE))
    return result, witness


def run(dest):
    nav, *inputs = load()
    data = {m: table(m, *inputs) for m in BOOKS}
    summary, examples = [], []
    for a, b in PAIRS:
        record, rows = pair(a, b, nav, data)
        summary.append(record)
        examples.extend(rows)
    dest.mkdir()
    write(dest/"order.csv", summary)
    write(dest/"order_cases.csv", examples)
    print("MATCH 16384 masks, 3 pairs and 4 common combinations")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
