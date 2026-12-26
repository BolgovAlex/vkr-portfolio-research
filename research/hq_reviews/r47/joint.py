"""Сверка R46. Исполнения, остатки, границы концентрации и общие снимки"""
import csv
from fractions import Fraction
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from reference import CASES, CENT, HQ, SCOPE, SID, SRC, check, keyed, lines, money, numbers, read, reference, usd

K = ("case", "model")
ORDER = K+(SID,)
METRICS = ("total", "depth", "mid_minus_10bp", "total_minus_mark")


def records(role, name, *keys):
    path = HQ/f"r46/results/{role}/output/{name}.csv"
    return numbers(path, *(keys or K))


def same(actual, expected, *key):
    for col, value in expected.items():
        check((usd(actual[col]) == value if col.endswith("_usd") else
               actual[col] == str(value)), *key, col)


def write(dest, rows):
    with dest.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def orders(fills, packets, marks):
    levels = records("sol_4", "levels", *ORDER, "level")
    check(levels == numbers(SRC/"slices.csv", *ORDER, "level"), "levels")
    execution = records("sol_4", "fills", *ORDER)
    detail = records("sol_4", "orders", *ORDER)
    cash = records("sol_3", "orders", *ORDER)
    positions = records("sol_2", "positions", *ORDER)
    exits = records("sol_1", "failed_exits", *ORDER)
    check(fills.keys() == cash.keys() == execution.keys() == detail.keys(), "fill keys")
    check(len(positions) == 413, "position keys")
    missed = set()
    for c in CASES:
        for (m, sid), p in packets.items():
            k = (c, m, sid)
            r = positions[k]
            h = int(p["held"])
            q = int(p["change"])
            f = fills.get(k)
            v = f["signed_qty"] if f else 0
            mark = marks[m, sid]
            failed = p["required_exit"] == "YES" and h+v > 0
            if failed:
                missed.add(k)
                same(exits[k], dict(held=h, filled_signed=v, after=h+v), k)
            same(r, dict(held=h, change=q, filled_signed=v, after=h+v, mark_usd=mark*CENT,
                         value_usd=(h+v)*mark*CENT, gross_usd=f["gross_usd"] if f else 0,
                         fees_usd=f["fee_usd"] if f else 0, required_exit=p["required_exit"],
                         failed_exit="YES" if failed else "NO",
                         price_cost_usd=(f["move_usd"]+f["spread_usd"]+f["depth_usd"]) if f else 0), k)
            if not q:
                continue
            same(execution[k], {t: z for t, z in f.items() if t not in ("curve", "mid")}, k)
            gross, fee = f["gross_usd"], f["fee_usd"]
            same(cash[k], dict(requested_qty=abs(q), filled_qty=abs(v), remaining_qty=abs(q-v),
                               held_before=h, held_after=h+v, gross_usd=gross, fee_usd=fee,
                               buy_debit_usd=gross+fee if q > 0 else 0,
                               sales_due_usd=gross-fee if q < 0 else 0,
                               reserve_usd=usd(p["reserve_usd"])), k, "cash")
            d = detail[k]
            if v:
                mid = f["mid"]
                check(Fraction(d["vwap_cents"]) == Fraction(gross, abs(v)*CENT) and
                      Fraction(d["slippage_bps"]) == Fraction(f["spread_usd"]+f["depth_usd"], abs(v)*mid)
                      and Fraction(d["depth_bps"]) == Fraction(f["depth_usd"], abs(v)*mid), k, "bps")
            else:
                check(d["vwap_cents"] == d["slippage_bps"] == d["depth_bps"] == "UNDEFINED", k)
    check(missed == exits.keys(), "exits")
    print("MATCH 1148 levels, 287 orders, 413 positions and", len(missed), "incomplete exits")


def matched(fills, marks):
    """Цена одной и той же части заявки в сравнении с WALK"""
    rows = records("sol_4", "contrasts")
    check(set(rows) == {(c, m) for c in ("THIN", "LAG") for m in "HBM"}, "contrasts")
    for (case, model), row in rows.items():
        qty = depth = all_in = full = 0
        for (c, m, sid), x in fills.items():
            if (c, m) != (case, model):
                continue
            base = fills["WALK", m, sid]
            n = abs(x["signed_qty"])
            check(n <= abs(base["signed_qty"]), "common volume")
            qty += n
            for sign, part in ((1, x), (-1, base)):
                side = 1 if part["signed_qty"] >= 0 else -1
                prefix = [price for v, price in part["curve"] for _ in range(v)][:n]
                depth += sign*side*(sum(prefix)-n*part["curve"][0][1])*CENT
                all_in += sign*((sum(prefix)-n*marks[m, sid])*side*CENT+sum(prefix)*3)
                full += sign*sum(part[k+"_usd"] for k in ("move", "spread", "depth", "fee"))
        same(row, dict(matched_qty=qty, matched_qty_depth_delta_usd=depth,
                       matched_qty_all_in_delta_usd=all_in, all_in_delta_usd=full,
                       volume_effect_all_in_usd=full-all_in), case, model)
    print("MATCH 6 common-quantity contrasts")


def rights(initial):
    prior = keyed(read(HQ/"r45/results/sol_3/output/rights.csv"), "model", SID, "origin")
    claims = records("sol_3", "rights", *ORDER, "origin")
    fe = records("sol_3", "fe_close_test")
    check(len(claims) == 126 and len(fe) == 21, "claims")
    for case in CASES:
        for (m, sid, origin), r in prior.items():
            t = claims[case, m, sid, origin]
            same(t, dict(amount_usd=usd(r["amount_usd"]), planned_date=r["planned_date"],
                         action="PRESERVE", incremental_credit_usd=0, actual_credit="UNKNOWN",
                         actual_available="UNKNOWN"), case, sid)
            if sid == "CUSIP.337932107":
                b = fe[case, m]
                credit = usd(r["amount_usd"])
                same(b, dict(rights_before_count=6, rights_after_count=5,
                             rights_before_usd=initial[m][1], rights_after_usd=initial[m][1]-credit,
                             free_cash_delta_inside_session_usd=0, credit_close_usd=credit,
                             delta_next_open_usd=credit, repeat="STOP"), case, m)
    print("MATCH 126 preserved rights and 21 separate FE tests")


def accounts(fills, expected, bands, initial):
    acct, cash, front = (records(r, name) for r, name in
                         [("sol_2", "accounts"), ("sol_3", "cash"), ("sol_1", "frontiers")])
    allowed = records("sol_1", "intervals", *K, "interval")
    old = records("sol_2", "mark_delta")
    timing = records("sol_3", "availability")
    comparison = records("astra", "by_case")
    check(acct.keys() == cash.keys() == front.keys() == expected.keys() ==
          old.keys() == timing.keys() == comparison.keys(), "21 cells")
    check(sum(map(len, bands.values())) == len(allowed), "intervals")
    rows = []
    for key, r in expected.items():
        case, m = key
        same(acct[key], {k: v for k, v in r.items() if k in
             ("cash_usd", "sales_due_usd", "rights_usd", "equity_usd", "fees_usd", "nav_usd",
              "slack80_usd", "slack10_usd", "tightest", "failed_exits")}, key, "balance")
        same(cash[key], {k: v for k, v in r.items() if k in
             ("reserve_usd", "cancel_release_usd", "price_release_usd", "buy_debit_usd",
              "sales_due_usd", "fees_usd", "cash_usd", "rights_usd")}, key, "debit")
        same(timing[key], dict(free_test_close_usd=r["cash_usd"], transition="STOP",
             cash_after_conditional_sales_settlement_usd=r["cash_usd"]+r["sales_due_usd"],
             actual_credit="UNKNOWN", actual_available="UNKNOWN", submission="STOP"), key)
        valid = min(r["slack80_usd"], r["slack10_usd"]) >= 0
        same(front[key], dict(slack80_at_1_usd=r["slack80_usd"], slack10_at_1_usd=r["slack10_usd"],
             incomplete_exits=r["failed_exits"], interval_count=len(bands[key]),
             admissible_at_1="YES" if valid else "NO", has_admissible="YES" if bands[key] else "NO"), key)
        for j, (lo, hi, inc) in enumerate(bands[key], 1):
            v = allowed[case, m, str(j)]
            check(Fraction(int(v["lower_num"]), int(v["lower_den"])) == lo and
                  Fraction(int(v["upper_num"]), int(v["upper_den"])) == hi and
                  v["lower_included"] == "YES" and v["upper_included"] == ("YES" if inc else "NO"),
                  key, "interval", j)
        fx = [f for k, f in fills.items() if k[:2] == key]
        complete = sum(f["remaining_qty"] == 0 for f in fx)
        zero = sum(f["signed_qty"] == 0 for f in fx)
        move, spread, walk = [sum(f[n+"_usd"] for f in fx) for n in ("move", "spread", "depth")]
        ten = sum(abs(f["signed_qty"])*f["mid"]*10 for f in fx)
        cost = move+spread+walk+r["fees_usd"]
        change = cost-initial[m][-1]
        same(comparison[key], dict(total_usd=cost, depth_usd=walk, mid_minus_10bp_usd=spread+walk-ten,
                                  total_minus_mark_usd=change), key)
        same(old[key], dict(mark_nav_usd=initial[m][2]-initial[m][-1],
                             price_cost_usd=move+spread+walk, nav_delta_usd=-change), key)
        check(usd(old[key]["filled_price_effect_usd"])+usd(old[key]["unfilled_fee_saving_usd"])
              == -change, key, "MARK")
        rows.append(dict(case=case, model=m, full=complete, partial=len(fx)-complete-zero, refused=zero,
            filled_shares=sum(abs(f["signed_qty"]) for f in fx), missed_exits=r["failed_exits"],
            move_usd=money(move), spread_usd=money(spread), depth_usd=money(walk), fee_usd=money(r["fees_usd"]),
            total_cost_usd=money(cost), mark_nav_delta_usd=money(-change), nav_usd=money(r["nav_usd"]),
            cash_usd=money(r["cash_usd"]), slack80_usd=money(r["slack80_usd"]),
            slack10_usd=money(r["slack10_usd"]), unit_admissible=front[key]["admissible_at_1"],
            scope=SCOPE))
    print("MATCH 21 balances, costs, cash, MARK deltas and admissible sets")
    return rows


def pairs(tables, bounds):
    ranges = records("astra", "bounds", "pair", "metric", "space")
    changes = records("astra", "walk", "pair", "metric", "goal")
    choices = records("astra", "vectors", "vector_id", SID)
    check(len(ranges) == len(changes) == 24, "pairs")
    used = set()
    rows = []
    for (pair, i), t in tables.items():
        key = pair, METRICS[i-1]
        def score(v):
            mode = {s: choices[v, s]["case"] for s in t}
            used.update((v, s) for s in t)
            return sum(t[s][c] for s, c in mode.items()), len(set(mode.values())), sum(
                c != "WALK" for c in mode.values())
        lo, hi, small, big, loss, reverse = bounds[pair, i]
        for space, a, b in [("UNIFORM", lo, hi), ("SHARED", small, big)]:
            row = ranges[*key, space]
            same(row, dict(min_usd=a, max_usd=b), key)
            check(row["sign"] == ("BOTH" if a < 0 < b else "POSITIVE" if a > 0 else
                                   "NEGATIVE" if b < 0 else "TOUCH"), key, space)
            for field, value in [("min_vector", a), ("max_vector", b)]:
                actual, count, _ = score(row[field])
                check(actual == value and (space != "UNIFORM" or count == 1), key, field)
        baseline = sum(r["WALK"] for r in t.values())
        for goal, n in [("LOSS", loss), ("REVERSAL", reverse)]:
            test = changes[*key, goal]
            same(test, dict(walk_usd=baseline, status="ATTAINED", min_changes=n), key, goal)
            witness, _, changed = score(test["vector_id"])
            check(changed == n and usd(test["witness_usd"]) == witness and
                  (witness*baseline < 0 if goal == "REVERSAL" else witness*baseline <= 0), key, goal)
        rows.append(dict(pair=pair, metric=key[1], uniform_min_usd=money(lo), uniform_max_usd=money(hi),
                         shared_min_usd=money(small), shared_max_usd=money(big), walk_usd=money(baseline),
                         loss=loss, reversal=reverse, scope=SCOPE))
    check(used == choices.keys(), "vectors")
    print("MATCH 24 ranges and 24 WALK thresholds using", len(used), "vector components")
    return rows


def run(dest):
    fills, expected, bands, tables, bounds = reference()
    packets, marks, initial = lines()
    orders(fills, packets, marks)
    rights(initial)
    matched(fills, marks)
    summary = accounts(fills, expected, bands, initial)
    results = pairs(tables, bounds)
    dest.mkdir(parents=True, exist_ok=False)
    write(dest/"execution.csv", summary)
    write(dest/"comparisons.csv", results)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
