"""Связать расчет капитала с движением денег R47"""
from fractions import Fraction as F
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from funding import A, B, HQ, MODELS, SCOPE, START, check, first_packet, inputs, keyed, read, write

OLD = HQ/"r47"
FINAL = "2020-02-03"
PAIRS = ("B-H", "B-M", "H-M")
K = ("model", "price", "payout")
SID = "security_id"


def records(role, name, *keys, scope=SCOPE):
    rows = read(OLD/f"results/{role}/output/{name}.csv")
    check(all(r["scope"] == scope for r in rows), role, name)
    return keyed(rows, *keys)


def same(row, **fields):
    for k, v in fields.items():
        check(F(row[k]) == v if k.endswith("_usd") else row[k] == str(v), k, row[k], v)


def packets(first, payments):
    room = records("sol_4", "price_room", "model", SID)
    check(room.keys() == first.keys(), "first")
    for k, (base, top) in first.items():
        same(room[k], archive_debit_usd=base, limit_debit_usd=top, room_usd=top-base)
    days = records("sol_4", "daily_packet_index", "date")
    positions = (OLD/"results/sol_4/output/daily_packets.jsonl").read_bytes()
    frames = keyed(read(OLD/"inputs/frames.csv"), "date")
    check(days.keys() == {k for k in frames if frames[k]["scope"] == SCOPE}, "calendar")
    ex, paid, end = {}, set(), 0
    for (date,), item in sorted(days.items()):
        check(int(item["offset_bytes"]) == end, date)
        part = positions[end:end+int(item["size_bytes"])]
        end += len(part)
        check(sha256(part).hexdigest() == item["sha256"], date)
        block = json.loads(part)
        ids = sorted(r[SID] for r in block["securities"])
        check(block["date"] == date and len(set(ids)) == int(frames[date,]["universe_count"]) and
              sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest() ==
              frames[date,]["universe_sha256"] and block["market_completeness"] == "UNKNOWN", date)
        for r in block["new_ex"]:
            check((r[SID], date) not in ex and r["origin"] == date, date)
            ex[r[SID], date] = r["scheduled_date"]
        for r in block["planned_payments"]:
            check(ex[r[SID], r["origin"]] == date, date)
            paid.add((r[SID], r["origin"], date))
    check(end == len(positions) and len(ex) == 5 and paid == payments.keys(), "events")
    req = records("sol_4", "requests", SID, scope="PREPARATION_ONLY")
    old = read(HQ/"r45/results/sol_3/output/rights.csv")
    tickets = read(HQ/"r43/inputs/tickets.csv")
    price = {r[SID] for r in read(HQ/"r45/results/sol_4/output/requests.csv")}
    check({s for s, in req} == {r[SID] for r in old+tickets} and len(req) == 24 and len(price) == 19,
          "request")
    for (s,), r in req.items():
        same(r, need_price="YES" if s in price else "NO", need_events="YES", events_status="UNKNOWN",
             market_requests=0, submission="STOP", actual_credit="UNKNOWN", actual_available="UNKNOWN")
    fe = records("sol_3", "fe_transition", "model", "policy", scope="PREPARATION_ONLY")
    check(len(fe) == 6, "FE")
    for m in MODELS:
        q = [r for r in old if r["model"] == m]
        amount = next(F(r["amount_usd"]) for r in q if r[SID] == "CUSIP.337932107")
        total = sum(F(r["amount_usd"]) for r in q)
        for mode in ("STRICT", "NEXT_CLOSE"):
            t = fe[m, mode]
            close = mode == "NEXT_CLOSE"
            same(t, open_before_count=6, open_after_count=6-close, open_before_usd=total,
                 open_after_usd=total-amount*close, modeled_inside_session_usd=0, transition="STOP",
                 actual_credit="UNKNOWN", actual_available="UNKNOWN",
                 conditional_close="2020-03-02" if close else "UNKNOWN")
            if close:
                same(t, modeled_credit_usd=amount, modeled_available_next_usd=amount)
            else:
                check(t["modeled_credit_usd"] == "UNKNOWN", m, mode)
    print("MATCH 30 buys, 22 daily records, 5 ex, 3 payments, 24 requests, 6 FE cases")
    return ex


def balances(summary, archive):
    cap = records("sol_1", "capital", *K)
    thr = records("sol_1", "thresholds", "model", "payout")
    cash = records("sol_2", "liquidity", *K, "date")
    bridge = records("sol_2", "nav_bridge", *K, "date")
    receipts = records("sol_3", "receipts", "model", "payout", "date")
    check(len(cap) == 12 and len(thr) == 6 and cash.keys() == bridge.keys() and len(cash) == 276
          and len(receipts) == 552, "counts")
    for entry in summary:
        m, policy = entry["model"], entry["payout"]
        r1, r2, base, paid = [F(entry[k+"_usd"]) for k in ("reserve1", "reserve2", "debit1", "paid")]
        t = thr[m, policy]
        check(F(int(t["shortfall_alpha_num"]), int(t["shortfall_alpha_den"])) ==
              F(entry["coefficient_max"]) and t["shortfall_lower_included"] == "NO", m, policy)
        for price, debit in [("ARCHIVE", base), ("LIMIT", r1)]:
            k = m, price, policy
            needed = max(r1, r2+debit-paid)
            same(cap[k], r1_usd=r1, r2_usd=r2, debit1_usd=debit, available_usd=paid,
                 minimum_usd=needed, buffer_usd=START-needed)
            blocked = False
            for day in sorted(d for book, d in archive if book == m):
                ar = archive[m, day]
                rec = receipts[m, policy, day]
                right = F(rec["open_usd"])
                missing = right-F(ar["archive_rights_usd"])
                change = debit-base if day > A else 0
                settled = F(ar["archive_settled_usd"])-change-missing
                due = F(ar["archive_unsettled_usd"])
                reserved = r1 if day == A else r2 if day == B else 0
                free = settled-reserved
                status = "PRO_FORMA" if blocked else ("STOP" if free < 0 else "FUNDED")
                blocked |= free < 0
                same(cash[*k, day], settled_usd=settled, reserved_usd=reserved, free_usd=free,
                     rights_usd=right, sales_due_usd=due, shortfall_usd=max(-free, 0), status=status)
                same(bridge[*k, day], free_usd=free, payout_on_close_usd=F(rec["paid_usd"]),
                     nav_usd=F(ar["archive_nav_usd"])-change, status=status)
                if day == B:
                    same(rec, available_next_usd=paid)
                    check(free == START-needed, k, day)
            check(blocked == (needed > START), k)
    print("MATCH 12 capital levels, 6 thresholds and 276 liquidity and NAV rows")


def guarantee(summary, payments):
    limits = records("astra", "guarantee", "price", "budget")
    rows = records("astra", "pieces", "curve", "bound", "budget", "x_left", "x_right")
    check(len(limits) == 8 and len(rows) == 36, "guarantees")
    data = {x["model"]: x for x in summary if x["payout"] == "PLAN"}
    def minimum(m, x, delayed):
        q = data[m]
        p = sum(v[m] for (_, _, d), v in payments.items() if d <= B) if not delayed else 0
        return max(F(q["reserve1_usd"]), F(q["debit1_usd"])+F(q["room_to_limit_usd"])*x
                   +F(q["reserve2_usd"])-p)
    for (price, budget), r in limits.items():
        g = max(minimum(m, int(price == "LIMIT"), int(budget)) for m in MODELS)
        same(r, minimum_usd=g, buffer_usd=START-g)
    # При любой общей задержке до второго резерва все книги теряют одну и ту же сумму
    check(all(len(set(p.values())) == 1 for (_, _, d), p in payments.items() if d <= B), "shared")
    for (curve, bound, budget, left, right), r in rows.items():
        for x in (F(left), F(right), (F(left)+F(right))/2):
            costs = {m: minimum(m, x, int(budget)) for m in MODELS}
            value = max(costs.values()) if curve == "G" else costs[curve[0]]-costs[curve[-1]]
            check(F(r["intercept_usd"])+x*F(r["slope_usd"]) == value, curve, x)
    print("MATCH 8 guarantees and 36 linear pieces")


def sensitivity(ex, archive):
    events = read(HQ/"r21/all_events.csv")
    ordered = sorted(ex, key=lambda x: (x[1], x[0]))
    choices = ["KDO" if ex[k] <= FINAL else "KO" for k in ordered]
    codes = ["".join(z) for z in product(*choices)]
    check(len(codes) == 108, "event combinations")
    accrual = {(r[SID], r["origin"], r["model"]): F(r["amount_usd"]) for r in events
               if r["type"] == "dividend_entitlement"}
    effects = records("astra", "sensitivity", "date", "metric", "budget", "pair")
    check(len(effects) == 1188, "effects")
    days = sorted({d for _, d in archive if d != A})
    for day in days:
        for pair in PAIRS:
            a, b = pair.split("-")
            delta = {(s, d): accrual[s, d, a]-accrual[s, d, b] for s, d in ordered if d <= day}
            for metric in ("nav", "settled", "rights"):
                k = "archive_"+metric+"_usd"
                base = F(archive[a, day][k])-F(archive[b, day][k])
                def value(code):
                    omitted = delayed = unpaid = 0
                    for event, op in zip(ordered, code):
                        if event not in delta or op == "K":
                            continue
                        x = delta[event]
                        if op == "O":
                            omitted += x
                            unpaid += x*(ex[event] <= day)
                        elif ex[event] <= day:
                            delayed += x
                    return {"nav": base-omitted, "settled": base-unpaid-delayed,
                            "rights": base-omitted+unpaid+delayed}[metric]
                table = {c: value(c) for c in codes}
                for budget in range(6):
                    feasible = {c: v for c, v in table.items() if 5-c.count("K") <= budget}
                    r = effects[day, metric, str(budget), pair]
                    low, high = min(feasible.values()), max(feasible.values())
                    same(r, base_usd=base, min_usd=low, max_usd=high)
                    check(feasible[r["min_code"]] == low and feasible[r["max_code"]] == high,
                          day, metric, budget, pair)
    print("MATCH 108 common assignments and 1188 ranges including witnesses")


def run(dest):
    first, second, payments = inputs()
    archive = keyed(read(HQ/"r21/results/sol_2/output/expected_daily.csv"), "book", "date")
    result = first_packet(first, second, payments)
    ex = packets(first, payments)
    balances(result, archive)
    guarantee(result, payments)
    sensitivity(ex, archive)
    dest.mkdir(parents=True, exist_ok=False)
    write(dest/"headroom.csv", result)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
