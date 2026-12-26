"""Независимые денежные сверки для теста R46, все суммы в миллионных долях USD"""
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ, ROOT = HERE.parent, HERE.parents[2]
SRC = HQ/"r46/inputs"
SID = "security_id"
CASES = ("DENSE", "WALK", "LAG", "THIN", "EDGE", "BUY_ONLY", "SELL_ONLY")
SCOPE = "SYNTHETIC_ONLY"
MODELS = "HBM"
CENT = 10_000


def check(ok, *keys):
    if not ok:
        raise ValueError(keys)


def read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def keyed(rows, *cols):
    result = {tuple(r[k] for k in cols): r for r in rows}
    check(len(result) == len(rows), "duplicate", cols)
    return result


def usd(text):
    return Decimal(text)*1_000_000


def money(micro):
    return format((Decimal(micro)/1_000_000).normalize(), "f")


def numbers(path, *cols):
    rows = read(path)
    check(all(r["scope"] == SCOPE for r in rows), path.name)
    return keyed(rows, *cols)


def lines():
    for item in (SRC/"handoff.sha256").read_text().splitlines():
        digest, name = item.split()
        check((ROOT/name).parent == SRC and sha256((ROOT/name).read_bytes()).hexdigest() == digest,
              "handoff", name)
    kit = read(SRC/"kit.csv")
    check(len(keyed(kit, "path")) == 5 and all(
        sha256((ROOT/r["path"]).read_bytes()).hexdigest() == r["sha256"] for r in kit), "kit")
    tickets = keyed(read(HQ/"r43/inputs/tickets.csv"), "model", SID)
    packets = keyed(read(HQ/"r45/results/sol_1/output/packets.csv"), "model", SID)
    rights = read(HQ/"r45/results/sol_3/output/rights.csv")
    controls = keyed(read(SRC/"readiness.csv"), "model")
    benchmark = numbers(HQ/"r45/inputs/portfolios.csv", "case", "model")
    check(tickets.keys() == packets.keys() and len(tickets) == 59 and len(rights) == 18, "roster")
    marks = {}
    for key, row in packets.items():
        t = tickets[key]
        check(all(row[k] == t[k] for k in ("held", "change", "target", "account_sha256"))
              and row["submission"] == "STOP", key)
        mark = Decimal(t["mark_usd"])*100
        check(mark == int(mark) and mark > 0, key)
        marks[key] = int(mark)
    initial = {}
    for m in MODELS:
        r = controls[m,]
        cash, claims = usd(r["cash_usd"]), usd(r["rights_usd"])
        position = sum(int(packets[k]["held"])*p*CENT for k, p in marks.items() if k[0] == m)
        start = cash+claims+position
        ref = benchmark["MARK", m]
        check(sum(usd(t["amount_usd"]) for t in rights if t["model"] == m) == claims and
              start == usd(ref["nav_usd"])+usd(ref["fees_usd"]) and
              r["price_reads"] == "0" and r["transition"] == "STOP", m, "start")
        initial[m] = cash, claims, start, usd(r["reserve_usd"]), usd(ref["fees_usd"])
    return packets, marks, initial


def distribution(packets, marks):
    """По накопленному объему восстановить все срезы и денежные эффекты"""
    depth = numbers(SRC/"depth.csv", "case", SID, "level")
    slices = numbers(SRC/"slices.csv", "case", "model", SID, "level")
    terms = keyed(read(HQ/"r44/inputs/conditions.csv"), SID)
    check(len(depth) == 532 and len(slices) == 1148 and len(terms) == 19, "snapshots")
    out = {}
    for case in CASES:
        for (m, sid), row in packets.items():
            n = int(row["change"])
            if not n:
                continue
            sign = 1 if n > 0 else -1
            side = "ask" if n > 0 else "bid"
            limit, mark = int(row["limit_cents"]), marks[m, sid]
            term = terms[sid,]
            check(int(term["limit_cents"]) == limit and int(term["mark_cents"]) == mark, sid)
            rows = [depth[case, sid, str(i)] for i in range(1, 5)]
            best = int(rows[0][side+"_cents"])
            total = int(rows[0]["ask_cents"])+int(rows[0]["bid_cents"])
            check(total % 2 == 0, "integer midpoint")
            mid = total//2
            seen = taken = gross = 0
            curve = []
            for j, r in enumerate(rows, 1):
                p, size = int(r[side+"_cents"]), int(r[side+"_qty"])
                check(size > 0 and (not curve or (p-curve[-1][1])*sign > 0), sid, j)
                if (p-limit)*sign <= 0:
                    seen += size
                v = min(seen, abs(n))-taken
                part = slices[case, m, sid, str(j)]
                check(int(part["price_cents"]) == p and int(part["signed_qty"]) == v*sign,
                      case, m, sid, j)
                taken += v
                gross += v*p
                curve.append((v, p))
            check((p-limit)*sign > 0, case, sid, "unobserved tail")
            move = sign*taken*(mid-mark)*CENT
            spread = sign*taken*(best-mid)*CENT
            walk = sign*(gross-taken*best)*CENT
            check(spread+walk+move == sign*(gross-taken*mark)*CENT and
                  min(spread, walk) >= 0, case, m, sid)
            out[case, m, sid] = dict(signed_qty=taken*sign, remaining_qty=abs(n)-taken,
                gross_usd=gross*CENT, move_usd=move, spread_usd=spread, depth_usd=walk,
                fee_usd=gross*3, mid=mid, curve=curve)
    check(len(out) == 287, "orders")
    return out


def balances(packets, marks, initial, fills):
    result = {}
    for case in CASES:
        for m, (cash, claims, start, reserve, mark_fee) in initial.items():
            equity = {}
            debit = due = cancel = better = fees = cost = fail = original = 0
            for (book, sid), r in packets.items():
                if book != m:
                    continue
                q, held = int(r["change"]), int(r["held"])
                price = marks[m, sid]
                x = fills.get((case, m, sid))
                qty = x["signed_qty"] if x else 0
                check(held+qty >= 0, m, sid, "sale")
                equity[sid] = (held+qty)*price*CENT
                fail += int(r["required_exit"] == "YES" and held+qty > 0)
                if not x:
                    continue
                gross, fee = x["gross_usd"], x["fee_usd"]
                fees += fee
                original += abs(q)*price*3
                cost += x["move_usd"]+x["spread_usd"]+x["depth_usd"]+fee
                if q < 0:
                    due += gross-fee
                else:
                    limit = int(r["limit_cents"])
                    debit += gross+fee
                    cancel += (q-qty)*limit*10003
                    better += (qty*limit-gross//CENT)*10003
            nav = cash-debit+due+claims+sum(equity.values())
            check(start-nav == cost and original == mark_fee and reserve <= cash and
                  debit+cancel+better == reserve and min(cancel, better) >= 0, case, m, "cash")
            result[case, m] = dict(cash_usd=cash-debit, sales_due_usd=due, rights_usd=claims,
                equity_usd=sum(equity.values()), fees_usd=fees, nav_usd=nav,
                slack80_usd=nav*8/10-sum(equity.values()), slack10_usd=nav/10-max(equity.values()),
                tightest=max(equity, key=equity.get), failed_exits=fail, reserve_usd=reserve,
                cancel_release_usd=cancel, price_release_usd=better, buy_debit_usd=debit)
    return result


def segments(case, model, packets, marks, initial, fills):
    """Перебор только точек изменения целого спроса, включая правый конец"""
    cash, _, nav, _, _ = initial[model]
    rows = {s: r for (m, s), r in packets.items() if m == model}
    values = {s: marks[model, s]*CENT*int(r["held"]) for s, r in rows.items()}
    # Каждая добавленная акция использует известный следующий уровень или не исполняется
    steps = {Fraction(0): [], Fraction(1): []}
    for sid, r in rows.items():
        n = int(r["change"])
        if not n:
            continue
        mark = marks[model, sid]
        x = fills[case, model, sid]
        if n < 0:
            values[sid] += x["signed_qty"]*mark*CENT
            nav += x["gross_usd"]-x["fee_usd"]+x["signed_qty"]*mark*CENT
            continue
        prices = [p for v, p in x["curve"] for _ in range(v)]
        for i in range(1, n+1):
            delta = mark*CENT if i <= len(prices) else 0
            debit = prices[i-1]*10003 if delta else 0
            steps.setdefault(Fraction(i, n), []).append(
                (sid, delta, debit, int(r["limit_cents"])*10003))
    reserve = 0
    intervals = []
    opened = None
    for a, events in sorted(steps.items()):
        for sid, delta, debit, add in events:
            reserve += add
            values[sid] += delta
            nav += delta-debit
        slack80 = nav*8/10-sum(values.values())
        slack10 = nav/10-max(values.values())
        good = min(slack80, slack10, cash-reserve) >= 0
        if good and opened is None:
            opened = a
        if not good and opened is not None:
            intervals.append((opened, a, False))
            opened = None
    if opened is not None:
        intervals.append((opened, Fraction(1), True))
    return intervals, (slack80, slack10), len(steps)


def contributions(packets, marks, fills):
    """Величины в порядке из задания Astra, общие снимки внутри пары"""
    zero = (0, 0, 0, 0)
    vals = {}
    for key, x in fills.items():
        case, m, sid = key
        v = abs(x["signed_qty"])
        slip = x["spread_usd"]+x["depth_usd"]
        total = x["move_usd"]+slip+x["fee_usd"]
        mark_fee = abs(int(packets[m, sid]["change"]))*marks[m, sid]*3
        vals[key] = (total, x["depth_usd"], slip-v*x["mid"]*10, total-mark_fee)
    universe = sorted({key[2] for key in vals})
    return {(a+"-"+b, i+1): {
        s: {c: vals.get((c, a, s), zero)[i]-vals.get((c, b, s), zero)[i] for c in CASES}
        for s in universe} for a, b in ("BH", "BM", "HM") for i in range(4)}


def extremes(table):
    """Динамическое программирование по точному числу замен в WALK"""
    common = [sum(t[c] for t in table.values()) for c in CASES]
    by_count = [(0, 0)]
    for t in table.values():
        shift = [v for k, v in t.items() if k != "WALK"]
        old = by_count
        by_count = []
        for n in range(len(old)+1):
            candidates = []
            if n < len(old):
                candidates.extend(v+t["WALK"] for v in old[n])
            if n:
                candidates.extend([old[n-1][0]+min(shift), old[n-1][1]+max(shift)])
            by_count.append((min(candidates), max(candidates)))
    start = common[CASES.index("WALK")]
    check(by_count[0] == (start, start), "baseline")
    def first(strict):
        if start:
            for n, (lo, hi) in enumerate(by_count):
                worst = min(lo*start, hi*start)
                if worst < 0 or (not strict and worst == 0):
                    return n
        return None
    return (min(common), max(common), min(lo for lo, _ in by_count),
            max(hi for _, hi in by_count), first(False), first(True))


def reference():
    packets, marks, initial = lines()
    fills = distribution(packets, marks)
    accounts = balances(packets, marks, initial, fills)
    bands = {}
    points = 0
    for key, r in accounts.items():
        bands[key], edge, count = segments(*key, packets, marks, initial, fills)
        check(edge == (r["slack80_usd"], r["slack10_usd"]), key, "unit")
        points += count
    tables = contributions(packets, marks, fills)
    bounds = {key: extremes(v) for key, v in tables.items()}
    print("SYNTHETIC_ONLY", len(fills), "orders,", len(accounts), "accounts,",
          points, "breakpoints,", len(bounds), "bounds")
    return fills, accounts, bands, tables, bounds


if __name__ == "__main__":
    reference()
