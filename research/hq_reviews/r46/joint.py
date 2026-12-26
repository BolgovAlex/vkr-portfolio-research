"""Проверка R45 без обращения к ценам после сигнала"""
from copy import deepcopy
import csv
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from research.hq_reviews.r45.results.sol_2.run import decide

SID = "security_id"
NA = "NOT_APPLICABLE"
V = ("signal", "account_sha256", "queue_sha256", "targets_sha256")
FEE = D("0.0003")
SCOPE = "SYNTHETIC_ONLY"
FE = "CUSIP.337932107"
AMOUNT = {"H": D("68.25"), "B": D("0"), "M": D("64.35")}


def check(condition, *key):
    if not condition:
        raise ValueError(key)


def read(path):
    with (HQ/path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def output(role, name):
    return read(f"r45/results/{role}/output/{name}.csv")


def index(rows, *keys):
    result = {tuple(r[k] for k in keys): r for r in rows}
    check(len(result) == len(rows), "duplicate", keys)
    return result


def csv_text(rows):
    buf = StringIO()
    writer = csv.DictWriter(buf, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def save(path, rows):
    path.write_bytes(csv_text(rows).encode("utf-8"))


def yn(flag):
    return "YES" if flag else "NO"


def pinned_input():
    spec = json.loads((HQ/"r45/inputs/request.json").read_bytes())
    pins = read("r45/inputs/kit.csv")
    check(len(index(pins, "path")) == 11, "kit")
    check(spec["inputs"] == {r["path"]: sha256((ROOT/r["path"]).read_bytes()).hexdigest()
                             for r in pins} == {r["path"]: r["sha256"] for r in pins}, "hash")
    check(spec["authorization"] == "NOT_GRANTED" and spec["event_coverage"] == "UNKNOWN"
          and spec["submission"] == spec["transition"] == "STOP" and
          all(spec[k] == 0 for k in ("allowed_new_observations", "allowed_trades",
                                     "allowed_optimizations", "annual_slots_granted", "price_reads")),
          "budget")


def challenge(data):
    zero = next(i for i, r in enumerate(data[0]) if r["change"] == "0")
    fe_b = next(i for i, r in enumerate(data[1]) if r["model"] == "B" and r[SID] == FE)
    for group, i, edit in [
            (0, zero, None), (0, 0, "duplicate"), (0, 1, {"queue_sha256": "0"*64}),
            (0, 0, {"submission": "PASS"}), (1, fe_b, {"blocks_transition": "NO"}),
            (1, fe_b, None), (2, 0, {"price_reads": "1"}), (2, 0, None),
            (2, next(i for i, r in enumerate(data[2]) if r["held_books"] != "NONE"),
             {"held_books": "NONE"})]:
        case = deepcopy(data)
        if edit is None:
            del case[group][i]
        elif edit == "duplicate":
            case[group].append(dict(case[group][i]))
        else:
            case[group][i].update(edit)
        before = deepcopy(case)
        try:
            decide(ROOT, *case)
        except ValueError:
            check(before == case, "mutated input")
        else:
            raise ValueError(("false admission", group, i, edit))
    print("MATCH 9 rejected changes, no mutation")


def cash_cells(model, orders, cash, cell, original):
    buys = [(int(r["target"])-int(r["held"]), int(r["limit_cents"]), int(r["change"]))
            for r in orders if int(r["change"]) > 0]
    cost = sum(q*p for q, p, _ in buys) * F(10003, 1000000)
    check(F(cash) < cost == F(cell["full_reserve_usd"]) == F(original["full_reserve_usd"]),
          model, "cash regime")
    lo = max(cost*n/q for q, _, n in buys)
    hi = min(cost*(n+1)/q for q, _, n in buys)
    check(lo <= F(cash) < hi and F(cell["cash_usd"]) == F(cash), model, "interval")
    for side, value, flag in [("lower", lo, "YES"), ("upper", hi, "NO")]:
        check(F(int(cell[side+"_num"]), int(cell[side+"_den"])) == value ==
              F(int(original[side+"_usd_num"]), int(original[side+"_usd_den"])) and
              cell[side+"_included"] == flag == original[side+"_included"], model, side)
    def vector(x):
        return [int(q*min(x/cost, 1)) for q, _, n in buys]
    target = [n for q, _, n in buys]
    check(vector(lo) == target != vector(hi), "open upper", model)
    return str(lo), str(hi)


def verify_joint():
    data = [output("sol_1", "packets"), output("sol_3", "rights"), output("sol_4", "requests")]
    before = deepcopy(data)
    decisions = decide(ROOT, *data)
    check(decisions == output("sol_2", "decision") and before == data, "decision")
    check(decide(ROOT, *[r[::-1] for r in data]) == decisions, "order")
    challenge(data)
    packets, rights, requests = data
    tickets = index(read("r43/inputs/tickets.csv"), "model", SID)
    preflight = index(read("r44/inputs/preflight.csv"), "model")
    old = index(read("r43/results/sol_3/output/rights.csv"), "model", SID, "origin")
    hashes = index(output("sol_1", "packet_hashes"), "model")
    deps = index(output("sol_1", "price_dependencies"), "model", SID)
    blocked = index(output("sol_2", "blockers"), "model", "reason")
    cells = index(output("astra", "r43_cells"), "model")
    bounds = index(read("r43/results/sol_1/output/bounds.csv"), "model")
    check(set(index(packets, "model", SID)) == set(tickets) == set(deps) and
          set(index(rights, "model", SID, "origin")) == set(old), "keys")
    check([len(rows) for rows in data] == [59, 18, 19] and len(blocked) == 12, "counts")
    check({d["model"] for d in decisions} == set(AMOUNT) and len(decisions) == 3, "models")
    orders, held = {}, {}
    total = []
    for d in decisions:
        m = d["model"]
        ref = preflight[m,]
        rows = sorted([r for r in packets if r["model"] == m], key=lambda r: r[SID])
        claims = [r for r in rights if r["model"] == m]
        check(all(all(r[k] == ref[k] for k in V) for r in rows+claims+[d]), m, "version")
        normal = []
        reserve = D(0)
        changes = exits = marks = 0
        for r in rows:
            sid = r[SID]
            t = tickets[m, sid]
            check(all(r[k] == t[k] for k in (*V, "held", "target", "change", "submission"))
                  and r["submission"] == "STOP", m, sid, "identity")
            n, h = int(r["change"]), int(r["held"])
            mark = D(t["mark_usd"])
            price = int(mark*105) if n > 0 else None
            if n < 0:
                price = int((mark*95).to_integral_value(rounding="ROUND_CEILING"))
            amount = D(n*price)*(1+FEE)/100 if n > 0 else D(0)
            must_sell = t["active"] == "False" and h > 0
            check(h+n >= 0 and (not must_sell or n == -h) and r["required_exit"] == yn(must_sell)
                  and r["limit_cents"] == (str(price) if n else NA)
                  and D(r["reserve_usd"]) == amount, m, sid, "limit")
            normal.append(dict(r, held=str(h), target=str(int(r["target"])), change=str(n),
                               reserve_usd=format(amount.normalize(), "f")))
            reserve += amount
            changes += bool(n)
            exits += must_sell
            marks += not n and h > 0
            if n:
                orders.setdefault(sid, set()).add(m)
            if h:
                held.setdefault(sid, set()).add(m)
            dep = deps[m, sid]
            check([dep[k] for k in ("limit_check", "valuation_if_refused", "valuation_if_filled",
                                    "valuation_without_order", "source_status", "price_reads")] ==
                  [yn(n), yn(h) if n else NA, yn(h+n) if n else NA, NA if n else yn(h),
                   "NOT_REQUESTED" if h or n else NA, "0"], m, sid, "dependencies")
        digest = sha256(csv_text(normal).encode()).hexdigest()
        check(digest == hashes[m,]["sha256"], m, "digest")
        for r in claims:
            original = old[m, r[SID], r["origin"]]
            check(all(original[k] == r[k] for k in original if k != "action") and
                  r["blocks_transition"] == yn(original["action"] == "STOP") == yn(r[SID] == FE)
                  and r["actual_credit"] == r["actual_available"] == "UNKNOWN", m, "rights")
        fe = next(r for r in claims if r[SID] == FE)
        check(D(fe["amount_usd"]) == AMOUNT[m] and fe["planned_date"] == "2020-03-01", m, "FE")
        for reason, status in [("FE_NONSESSION", "STOP"), ("EVENT_COVERAGE", "UNKNOWN"),
                               ("AUTHORIZATION", "NOT_GRANTED"), ("NEW_OBSERVATION_BUDGET", "0")]:
            b = blocked[m, reason]
            is_fe = reason == "FE_NONSESSION"
            check(all(b[k] == d[k] for k in V) and b["status"] == status and
                  b["persists_after_fe"] == yn(not is_fe) and all(
                      b[k] == (fe[k] if is_fe else NA) for k in (SID, "planned_date", "amount_usd")),
                  m, reason)
        check(d["policy"] == "STRICT" and d["authorization"] == "NOT_GRANTED"
              and d["event_coverage"] == "UNKNOWN" and d["transition"] == d["submission"] == "STOP"
              and d["price_reads"] == "0" and d["blocking_rights"] == ref["blocking_rights"] == "1"
              and d["rows"] == ref["rows"] == str(len(rows))
              and d["changes"] == ref["nonzero"] == str(changes)
              and d["rights"] == ref["open_rights"] == str(len(claims))
              and int(d["price_keys"]) == changes+marks
              and D(d["reserve_usd"]) == reserve == D(ref["reserve_usd"]), m, "report")
        cash = reserve+D(ref["unused_usd"])
        lo, hi = cash_cells(m, rows, cash, cells[m,], bounds[m,])
        total.append(dict(d, packet_sha256=digest, exits=exits, held_without_order=marks,
                          cash_usd=cash, rights_usd=sum(D(r["amount_usd"]) for r in claims),
                          fe_usd=AMOUNT[m], lower_usd=lo, upper_usd=hi))
    check(set(k[0] for k in index(requests, SID)) == orders.keys() | held.keys(), "requests")
    for r in requests:
        sid = r[SID]
        a, b = orders.get(sid, set()), held.get(sid, set())
        check(all(r[k] == ("|".join(sorted(s)) or "NONE") for k, s in
                  [("order_books", a), ("held_books", b), ("required_books", a | b)])
              and r["price_reads"] == "0" and r["source_status"] == "NOT_REQUESTED", sid)
    check([sum(int(r[k]) for r in total) for k in ("changes", "exits", "held_without_order")]
          == [41, 11, 9], "summary")
    print("MATCH 59 lines, 3 hashes, 18 rights, 19 requests, 12 reasons, 0 reads")
    return total


def verify_pairs():
    ledger = index(read("r45/inputs/ledger.csv"), "case", "model", "mode")
    pairs = index(output("astra", "equivalence"), "case", "model")
    keys = index(output("astra", "fe_keys"), "model", "mode")
    cases = ("MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY")
    check(len(pairs) == 15 and len(keys) == 6 and len(ledger) == 33, "ledger")
    for m, amount in AMOUNT.items():
        check(ledger["NOT_RUN", m, "STRICT"]["status"] == "STOP", m)
        for mode in ("KEEP", "PLAN_CLOSE"):
            k = keys[m, mode]
            paid = mode == "PLAN_CLOSE"
            check(k["fe_open"] == yn(not paid) and k["fe_paid"] == yn(paid)
                  and D(k["fe_usd"]) == amount and D(k["available_today_delta_usd"]) == 0
                  and D(k["available_next_delta_usd"]) == (amount if paid else 0)
                  and k["actual_available"] == "UNKNOWN", m, mode)
        for case in cases:
            r = pairs[case, m]
            a, b = (ledger[case, m, mode] for mode in ("KEEP", "PLAN_CLOSE"))
            check(a["scope"] == b["scope"] == r["scope"] == SCOPE and
                  r["full_state_equal"] == "NO" and r["next_orders"] == "UNKNOWN", m, case)
            for before, after, value in [("nav", "nav", 0), ("cash_close", "cash", amount),
                                         ("rights", "rights", -amount)]:
                check(D(b[before+"_usd"])-D(a[before+"_usd"]) == value ==
                      D(r[after+"_gap_usd"]), case, m, before)
    examples = index(output("astra", "examples"), "example")
    for name in ("CROSS", "SAME"):
        r = examples[name,]
        cost = D(r["limit_cents"])*(1+FEE)/100
        check(cost == D(r["threshold_usd"]) and r["held"] == "0" and r["target"] == "1"
              and D(r["nav_a_usd"]) == D(r["nav_b_usd"]), name)
        for side in "ab":
            cash = D(r[f"cash_{side}_usd"])
            check(cash+D(r[f"rights_{side}_usd"]) == D(r[f"nav_{side}_usd"]) and
                  int(cash >= cost) == int(r["buy_"+side]), name, side)
        check((r["buy_a"] == r["buy_b"]) == (name == "SAME"), name)
    # Две одинаковые покупки пересекают общий порог одновременно
    threshold = F(10003, 10000)
    def lots(x):
        return [int(2*x/(4*threshold)) for _ in range(2)]
    check(lots(2*threshold-F(1, 10**6)) == [0, 0] and lots(2*threshold) == [1, 1],
          "joint threshold")
    print("MATCH 15 pairs, 6 FE states, 3 cash bands, 2 examples and joint threshold")


if __name__ == "__main__":
    pinned_input()
    summary = verify_joint()
    verify_pairs()
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=False)
    save(target/"readiness.csv", summary)
