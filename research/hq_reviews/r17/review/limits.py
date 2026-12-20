import ast
import csv
import hashlib
import json
import subprocess
from collections import Counter, defaultdict
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING, localcontext, Context
from fractions import Fraction as Q

pin = "625977a2a1af9dbdca15211f63642dd51b801cf8"
research = "research/"
hq = research + "hq_reviews/r17/"
policy = research + "mop_dynamic_policy/"
n2 = policy + "lot_boundary_n2/package/"
n3 = policy + "markowitz_kkt_n3/results/"


def git(path):
    return subprocess.check_output(["git", "show", pin + ":" + path])


def tab(path):
    return list(csv.DictReader(git(path).decode().splitlines()))


def key(r):
    return r["model"], r["signal"]


pinned = json.loads(git(hq + "inputs.json"))
for path, digest in pinned.items():
    assert hashlib.sha256(git(path)).hexdigest() == digest, path
code = "tools/s09/conditional_path_2020.py"
parsed = ast.parse(git(code))
(routine,) = [
    node for node in parsed.body if isinstance(node, ast.FunctionDef) and node.name == "nominal_orders"
]
namespace = dict(D=D, ROUND_FLOOR=ROUND_FLOOR, ROUND_CEILING=ROUND_CEILING)
exec(compile(ast.Module(body=[routine], type_ignores=[]), code, "exec"), namespace)
order = namespace["nominal_orders"]

fee = Q(3, 10000)
bounds = [Q(4, 5), Q(1, 10)]
qnav = {key(r): r for r in tab(n2 + "decisions.csv")}
inp = defaultdict(dict)
for r in tab(n2 + "intervals.csv"):
    if r["direction"] == "up":
        inp[key(r)][r["security_id"]] = r
proof = defaultdict(list)
for r in tab(n3 + "lots.csv"):
    proof[r["signal"], r["security_id"]].append(r)
assert len(proof) == 226
expected_holds = {(r["signal"], r["security_id"]): r for r in tab(hq + "holds.csv")}
near = {
    (r["signal"], r["security_id"])
    for r in tab(research + "hq_reviews/r15/lots.csv")
    if r["series"] == "markowitz_standard"
}
packets = defaultdict(dict)
for r in tab(hq + "packets.csv"):
    packets[key(r), r["rule"]][r["security_id"]] = r
reported = {(key(r), r["rule"], r["scenario"]): r for r in tab(hq + "limits.csv")}
riskcount = Counter()
for ((model, day), rule), lines in packets.items():
    ids = list(sorted(lines))
    state = qnav[model, day]
    nav, cash = map(D, (state["nav_usd"], state["cash_usd"]))
    held = {i: D(inp[model, day][i]["held"]) for i in ids}
    marks = {i: D(inp[model, day][i]["mark_price_usd"]) for i in ids}
    targets = {i: D(inp[model, day][i]["saved_weight"]) for i in ids}
    subset_archive = dict()
    if model == "M":
        for i in ids:
            group = proof[day, i]
            archive = float(inp[model, day][i]["submitted_signed_before"])
            aweights = {r["archive_weight"] for r in group}
            assert len(aweights) == 1 and D(aweights.pop()) == targets[i]
            assert all(D(r["archive_submission"]) == archive for r in group)
            assert all(D(r["held"]) == held[i] and D(r["effective_lot_mark_usd"]) == marks[i] for r in group)
    chosen = {}
    if rule == "hold":
        for i in ids:
            p = proof[day, i]
            assert len(p) == 4
            if all(r["classification"] == "hold_interior" for r in p):
                chosen[i] = int(held[i])
                h = expected_holds.pop((day, i))
                nearest = next(
                    r
                    for r in p
                    if r["interpolation"] == "separate" and r["current_representation"] == "binary64"
                )
                assert int(h["archived_signed"]) == D(nearest["archive_submission"])
                assert int(h["binary_fraction_signed"]) == D(nearest["exact_raw_signed"])
                assert int(h["binary_string_signed"]) == D(nearest["nearest_raw_signed"])
                assert int(h["proposed_signed"]) == 0 and int(h["held"]) == held[i]
                assert int(h["in_near25"]) == ((day, i) in near)
                assert int(h["input_dependent"]) == (len({int(r["exact_target_lots"]) for r in p}) > 1)
                for r in p:
                    w = Q(held[i] * marks[i]) / Q(nav)
                    assert Q(r["exact_target_fraction"]) == (
                        Q(float(w)) if r["current_representation"] == "binary64" else w
                    )
                    assert Q(r["hold_slack"]) > 0
                riskcount["hold_strict"] += 1
                riskcount["hold_archived_sales"] += int(h["archived_signed"] == "-1")
                riskcount["hold_input_dependent"] += int(h["input_dependent"])
                if not int(h["in_near25"]):
                    print("Outside N2", h)
            else:
                lots = {int(r["exact_target_lots"]) for r in p}
                assert len(lots) == 1
                chosen[i] = lots.pop()
        for i, j in chosen.items():
            # Середина ячейки количества для проверки штатного преобразования
            targets[i] = (D(j) + D(".5")) * marks[i] / nav
    with localcontext(Context(prec=40)):
        oracle = {
            i: (q, price) for i, q, price in order(targets, marks, held, nav, cash, D(".0003"), D(".05"))
        }
        reserve_raw = D(0)
        reserve_sub = D(0)
        raw, d0 = [], []
        for i in ids:
            r = lines[i]
            expected_qty, expected_price = oracle.get(i, (D(0), None))
            actual_raw = int(nav * targets[i] / marks[i]) - held[i]
            assert actual_raw == D(r["raw"])
            assert expected_qty == D(r["sent"])
            assert (D(r["limit"]) if r["limit"] else None) == expected_price
            if actual_raw > 0:
                reserve_raw += (
                    actual_raw * (marks[i] * D("1.05")).quantize(D(".01"), rounding=ROUND_FLOOR) * D("1.0003")
                )
            if expected_qty > 0:
                reserve_sub += expected_qty * expected_price * D("1.0003")
            if rule == "hold":
                for p in proof[day, i]:
                    if p["current_representation"] == "exact":
                        assert D(p["exact_submission"]) == expected_qty
                        assert (D(p["exact_limit"]) if p["exact_limit"] else None) == expected_price
            elif model == "M":
                for p in proof[day, i]:
                    assert (D(p["archive_limit"]) if p["archive_limit"] else None) == expected_price
            raw.append(int(actual_raw))
            d0.append(int(expected_qty))
        assert reserve_sub <= cash
        riskcount[rule, "scaled"] += int(reserve_raw > cash)

    def calc(d, prices):
        cash0 = Q(nav) - sum(Q(held[i]) * Q(marks[i]) for i in ids)
        cash1 = cash0 - sum(Q(x) * pr + abs(Q(x)) * pr * fee for x, pr in zip(d, prices))
        e = [Q(held[i] + x) * Q(marks[i]) for i, x in zip(ids, d)]
        w = cash1 + sum(e)
        return [bounds[0] * w - sum(e)] + [bounds[1] * w - v for v in e]

    mp = list(map(Q, (marks[i] for i in ids)))
    lp = [Q(oracle[i][1]) if i in oracle else Q(marks[i]) for i in ids]
    zeros = [0] * len(ids)
    start = calc(zeros, mp)

    def box(d, pt):
        base = calc(zeros, pt)
        effects = []
        for idx, v in enumerate(d):
            axes = [0] * len(ids)
            axes[idx] = v
            effects.append([s - e for s, e in zip(calc(axes, pt), base)])
        lows = [v + sum(min(sl, 0) for sl in impact) for v, impact in zip(base, zip(*effects))]
        for k, low in enumerate(lows):
            witness = [v * (de[k] < 0) for v, de in zip(d, effects)]
            assert calc(witness, pt)[k] == low
        return lows

    for test, expect in [
        ("start", start),
        ("target", calc(raw, mp)),
        ("full_mark", calc(d0, mp)),
        ("box_mark", box(d0, mp)),
        ("full_limit", calc(d0, lp)),
        ("box_limit", box(d0, lp)),
    ]:
        a = reported.pop(((model, day), rule, test))
        assert Q(a["risky_slack_usd"]) == expect[0], a
        worst_name = min(expect[1:])
        assert worst_name == Q(a["name_slack_usd"]) and expect[1 + ids.index(a["tightest"])] == worst_name, a
        assert int(a["violating_names"]) == sum(e < 0 for e in expect[1:]), a
        assert int(a["new_name_violations"]) == sum(x < 0 <= s for x, s in zip(expect[1:], start[1:])), a
        assert int(a["new_total_violation"]) == int(expect[0] < 0 <= start[0]), a
        assert D(a["raw_reserve_usd"]) == reserve_raw and D(a["sent_reserve_usd"]) == reserve_sub, a
        riskcount[rule, test, "total"] += int(expect[0] < 0)
        riskcount[rule, test, "name"] += int(worst_name < 0)
        riskcount[rule, test, "either"] += int(min(expect) < 0)
        riskcount[rule, test, "any_new_total"] += int(expect[0] < 0 <= start[0])
        riskcount[rule, test, "any_new_name"] += int(any(x < 0 <= s for x, s in zip(expect[1:], start[1:])))
        riskcount[rule, test, "either_new_system"] += int(min(expect) < 0 <= min(start))
assert not reported and not expected_holds
for k in sorted(riskcount, key=str):
    print(k, riskcount[k])
print(
    len(pinned),
    "hashes",
    len(proof),
    "keys",
    len(qnav),
    "archive states",
    len(packets),
    "packets",
    sum(len(q) for q in packets.values()),
    "rows",
)
