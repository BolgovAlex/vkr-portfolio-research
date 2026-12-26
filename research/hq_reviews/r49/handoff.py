"""Входы искусственного опыта R49 без обращения к рыночному продолжению"""
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
SOURCES = (
    "r43/inputs/tickets.csv",
    "r44/inputs/preflight.csv",
    "r44/inputs/synthetic.csv",
    "r45/results/sol_1/output/packets.csv",
    "r45/results/sol_3/output/rights.csv",
    "r47/results/sol_4/output/requests.csv",
    "r44/results/sol_4/output/fills.csv",
)
SCOPE = "SYNTHETIC_ONLY"
FE = "CUSIP.337932107"
EX = {0: (FE, 200_000, 2), 1: ("CUSIP.00206R102", 150_000, 3), 2: ("CUSIP.478160104", 250_000, None)}
ORIGIN = "account_sha256", "queue_sha256", "targets_sha256"


def require(ok, *message):
    if not ok:
        raise ValueError("STOP", *message)


def exact(value, unit=1_000_000):
    product = Fraction(value) * unit
    require(product.denominator == 1, value)
    return int(product)


def index(file, *keys):
    with (HQ/file).open(encoding="utf-8", newline="") as src:
        items = list(csv.DictReader(src))
    table = {tuple(r[k] for k in keys): r for r in items}
    require(len(items) == len(table), file, "duplicate")
    return table


def books(tickets, headers, packets, rights):
    require(tickets.keys() == packets.keys() and len(tickets) == 59 and len(rights) == 18, "keys")
    require(set(headers) == {(m,) for m in "HBM"}, "books")
    result = {}
    for (m,), h in sorted(headers.items()):
        require(h["transition"] == h["submission"] == "STOP" and h["price_reads"] == "0", m)
        pos, previous = {}, []
        for (model, sid), row in sorted(packets.items()):
            if model != m:
                continue
            ticket = tickets[m, sid]
            require(all(h[k] == ticket[k] == row[k] for k in (*ORIGIN, "signal")), m, sid)
            require(all(ticket[k] == row[k] for k in ("held", "target", "change", "submission")), sid)
            change = int(row["change"])
            limit = int(row["limit_cents"]) if change else None
            require(exact(row["reserve_usd"]) == max(change, 0)*(limit or 0)*10003, sid)
            pos[sid] = dict(held=int(row["held"]), change=change, limit_cents=limit,
                            mark_cents=exact(ticket["mark_usd"], 100), exit=row["required_exit"] == "YES")
        for (model, sid, origin), row in sorted(rights.items()):
            if model == m:
                require(all(h[k] == row[k] for k in (*ORIGIN, "signal")), m, sid)
                require((sid == FE) == (row["blocks_transition"] == "YES"), sid)
                previous.append(dict(sid=sid, origin=origin, amount=exact(row["amount_usd"]),
                                     due=0 if sid == FE else None))
        reserve = sum(r["change"]*r["limit_cents"]*10003 for r in pos.values() if r["change"] > 0)
        require(len(pos) == int(h["rows"]) and len(previous) == 6 and
                sum(r["due"] == 0 for r in previous) == 1 and reserve == exact(h["reserve_usd"]), m)
        outside = {s: 0 for s, _, _ in EX.values() if s not in pos}
        require(outside == ({FE: 0} if m == "B" else {}), m, "outside positions")
        result[m] = dict(source={k: h[k] for k in ORIGIN}, outside_zero=outside,
                         cash=reserve+exact(h["unused_usd"]),
                         reserve=reserve, positions=pos, rights=previous)
    return result


def scenarios(prices, needed, events):
    result = {}
    names = {case for case, _ in prices}
    require(names == {"MARK", "TOUCH", "NONE", "BUY_ONLY", "SELL_ONLY"}, "cases")
    require(set(prices) == {(case, sid) for case in names for sid in needed}, "price keys")
    for case in sorted(names):
        days = []
        for t in range(5):
            marks = {}
            for i, sid in enumerate(needed):
                r = prices[case, sid]
                require(r["scope"] == SCOPE, case, sid)
                offset = (17*i + 11*t) % 41 - 20 if t else 0
                marks[sid] = int(r["close_cents"]) + offset
                require(marks[sid] > 0, case, t, sid)
            ex = {}
            if t in EX:
                sid, rate, due = EX[t]
                ex[sid] = dict(rate=rate, due=due, origin="D"+str(t))
            coverage = {s: int(s in ex) for s in events}
            days.append(dict(scope=SCOPE, case=case, t=t, marks=marks, coverage=coverage, ex=ex))
        result[case] = days
    return result


def fixtures(data, tape, fills):
    """Фиксированные входы для автономной разработки до совместной сборки модулей"""
    result = {}
    require(len(fills) == 205, "fills")
    for case, days in tape.items():
        result[case] = {}
        for m, book in data.items():
            pos = book["positions"]
            deals = {s: r for (a, b, s), r in fills.items() if a == case and b == m}
            require(set(deals) == {s for s, r in pos.items() if r["change"]}, case, m)
            amounts = {}
            debit = proceeds = fees = 0
            for s, r in deals.items():
                require(r["scope"] == SCOPE and int(r["close_cents"]) == days[0]["marks"][s], s)
                require(all(book["source"][k] == r[k] for k in ORIGIN), s)
                q = amounts[s] = int(r["filled_signed"])
                cost = exact(r["gross_usd"])
                fee = exact(r["fee_usd"])
                fees += fee
                if q > 0:
                    debit += cost+fee
                elif q < 0:
                    proceeds += cost-fee
            after = {s: row["held"]+amounts.get(s, 0) for s, row in pos.items()}
            due = [sum(r["amount"] for r in book["rights"] if r["due"] == t) for t in range(5)]
            grant = [0]*5
            for t, (s, rate, deadline) in EX.items():
                if s in book["outside_zero"]:
                    quantity = book["outside_zero"][s]
                else:
                    quantity = pos[s]["held"] if t == 0 else after[s]
                grant[t] = rate * quantity
                if deadline is not None:
                    due[deadline] += grant[t]
            result[case][m] = dict(scope=SCOPE, fills=amounts, after=after, debit=debit,
                                    proceeds=proceeds, fees=fees, grant=grant, pay=due)
    return result


def run(dest):
    a, b, c, d, e, f, g = SOURCES
    requests = index(f, "security_id")
    needed = sorted(s for (s,), r in requests.items() if r["need_price"] == "YES")
    events = sorted(s for (s,), r in requests.items() if r["need_events"] == "YES")
    require(len(needed) == 19 and len(events) == len(requests) == 24, "coverage")
    data = books(index(a, "model", "security_id"), index(b, "model"),
                 index(d, "model", "security_id"), index(e, "model", "security_id", "origin"))
    priced = {s for book in data.values() for s, row in book["positions"].items()
              if row["held"] or row["change"]}
    require(priced == set(needed), "holdings and orders")
    require(sum(bool(r["change"]) for book in data.values() for r in book["positions"].values()) == 41,
            "nonzero")
    require(set(events) == {s for book in data.values() for s in book["positions"]} |
            {r["sid"] for book in data.values() for r in book["rights"]}, "event keys")
    seed = dict(scope=SCOPE, submission="STOP", market="NOT_GRANTED", books=data,
                price_keys=needed, event_keys=events, settlement_days={"REGULAR": [1,2], "GAP": [2,3]})
    tape = scenarios(index(c, "case", "security_id"), needed, events)
    examples = fixtures(data, tape, index(g, "case", "model", "security_id"))
    dest.mkdir()
    with (dest/"kit.csv").open("x", encoding="utf-8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["path", "sha256"])
        for name in SOURCES:
            file = HQ/name
            writer.writerow([file.relative_to(ROOT).as_posix(), sha256(file.read_bytes()).hexdigest()])
    for name, value in (("seed", seed), ("tape", tape), ("examples", examples)):
        (dest/(name+".json")).write_text(json.dumps(value, sort_keys=True, indent=2)+"\n", encoding="utf-8")
    print("MATCH 7 sources, 59 positions, 18 rights, 5 artificial tapes, 2 settlement schedules")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
