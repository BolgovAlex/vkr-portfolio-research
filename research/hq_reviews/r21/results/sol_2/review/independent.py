"""Независимая сверка состояний R21 суммированием префиксов исходных операций."""
from collections import Counter
import csv
from fractions import Fraction as F
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys

MODULE = Path("research/hq_reviews/r21/results/sol_2")
LOCK = "ff7b737a54931b9150eb2e149597977e55edcc21"
SNAPSHOT = "85e8456fc84db118d913e2a033a4f4fecaab8162"
ASSIGN = "a4bf36e469be70b011ec177a6ce06bb5e0c2e7b1"
BOOKS = ("H", "B", "M")
INIT, SIGNAL, END = "2019-12-31", "2020-01-31", "2020-02-03"
IN = ("calendar.csv", "archive_fills.csv", "expected_cost.csv", "all_events.csv",
      f"{INIT}/marks.csv", f"{INIT}/closes.csv", f"{SIGNAL}/marks.csv", f"{SIGNAL}/closes.csv")
PLANS = (f"{INIT}/events.csv", f"{SIGNAL}/events.csv")
REFS = ("archive_orders.csv", "expected_daily.csv", "balances.csv", "instruments.csv")
TRADE = ("model", "signal", "execution", "security_id")
EVENT = ("model", "date", "security_id", "type", "origin")
ENTITLE = "dividend_entitlement"
PAY = "dividend_payment"
DAILY_FIELDS = tuple(f"archive_{f}_usd" for f in ("settled", "unsettled", "rights", "equity", "nav"))


def insist(ok, detail):
    if not ok:
        raise ValueError(detail)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def csv_rows(body):
    return list(csv.DictReader(io.StringIO(body.decode("utf-8"), newline="")))


def keyed(records, keys, convert):
    indexed = {}
    for row in records:
        key = tuple(row[k] for k in keys)
        insist(key not in indexed, ("duplicate", key))
        indexed[key] = convert(row)
    return indexed


def verify_pin(repo, record):
    spec = f"{record['revision']}:{record['path']}"
    data = git(repo, "show", spec)
    insist(hashlib.sha256(data).hexdigest() == record["sha256"], ("sha256", spec))
    insist(git(repo, "rev-parse", spec).strip().decode() == record["git_blob"], ("blob", spec))
    return data


def pinned(repo):
    raw = git(repo, "show", f"{LOCK}:{MODULE}/inputs.json")
    insist(raw == (repo / MODULE / "inputs.json").read_bytes(), "manifest changed after preregistration")
    lock = json.loads(raw)
    insist((lock["assignment_commit"], lock["snapshot_commit"]) == (ASSIGN, SNAPSHOT), "revision")
    for group, names in (("inputs", IN), ("plan_evidence", PLANS), ("checks", REFS)):
        insist(lock[group].keys() == set(names), ("pins", group))
        insist(all(x["revision"] == SNAPSHOT for x in lock[group].values()), ("cut", group))
    for pin in lock["rules"].values():
        verify_pin(repo, pin)
    return lock


def prepare(repo, lock):
    return {key: csv_rows(verify_pin(repo, entry)) for group in ("inputs", "plan_evidence")
            for key, entry in lock[group].items()}


def build(raw, end):
    """Сначала физический выбор разрешенных дат, затем расчет без чтения невыбранных значений."""
    dates = [r["date"] for r in raw["calendar.csv"] if r["date"] <= end]
    insist(len(dates) == (22 if end == SIGNAL else 23) and tuple(sorted(set(dates))) == tuple(dates), dates)
    trades = keyed((r for r in raw["archive_fills.csv"] if r["execution"] in dates), TRADE,
                   lambda r: (int(r["archived_fill"]), F(r["fill_price_usd"])))
    fees = keyed((r for r in raw["expected_cost.csv"] if r["execution"] in dates), TRADE,
                 lambda r: F(r["commission_usd"]))
    insist(trades.keys() == fees.keys(), "trade and fee keys")
    marks = keyed((r for signal in (INIT, SIGNAL) for r in raw[f"{signal}/marks.csv"]), ("signal", "security_id"),
                  lambda r: (r["active"] == "1", F(r["mark_usd"])))
    close = keyed((r for signal in (INIT, SIGNAL) for r in raw[f"{signal}/closes.csv"] if r["date"] in dates),
                  ("date", "security_id"), lambda r: F(r["close_usd"]))
    events = keyed((r for r in raw["all_events.csv"] if r["date"] <= end), EVENT,
                   lambda r: F(r["amount_usd"]))
    plans = keyed((r for signal in (INIT, SIGNAL) for r in raw[f"{signal}/events.csv"] if r["date"] in dates),
                  ("date", "security_id"), lambda r: (r["scheduled_date"], F(r["per_share_usd"])))
    insist(len(trades) == (30 if end == SIGNAL else 67), ("trades", end, len(trades)))
    insist(len(close) == (336 if end == SIGNAL else 358), ("closes", end, len(close)))
    return dates, trades, fees, marks, close, events, plans


def positions(trades, book, date, through=True):
    shares = Counter()
    for (model, _, execution, sid), (qty, _) in trades.items():
        if model == book and (execution < date or (through and execution == date)):
            shares[sid] += qty
    insist(all(q >= 0 for q in shares.values()), (book, date, "position"))
    return +shares


def rebuild(raw, end):
    dates, trades, fees, marks, close, events, plans = build(raw, end)
    expected_events = {}
    for (ex, sid), (planned, rate) in plans.items():
        for book in BOOKS:
            amount = positions(trades, book, ex, False)[sid] * rate
            expected_events[book, ex, sid, ENTITLE, ex] = amount
            if planned <= end:
                expected_events[book, planned, sid, PAY, ex] = amount
    insist(expected_events == events, ("ex amounts/payments", set(expected_events.items()) ^ set(events.items())))
    daily, states, holdings, rights = {}, {}, {}, {}
    for book in BOOKS:
        for day in dates:
            held = positions(trades, book, day)
            before = positions(trades, book, day, False)
            purchases, proceeds = F(0), F(0)
            for key, (qty, price) in trades.items():
                model, _, execution, sid = key
                if model != book or execution > day:
                    continue
                insist(fees[key] == abs(qty) * price * F(3, 10000), (key, "fee"))
                insist(qty >= 0 or before[sid] >= -qty or execution < day, (key, "sale"))
                if qty > 0:
                    purchases += qty * price + fees[key]
                elif qty < 0:
                    proceeds += -qty * price - fees[key]
            pay_before = sum((amount for (b, d, _, kind, _), amount in events.items()
                              if b == book and d < day and kind == PAY), F(0))
            pay_on = sum((amount for (b, d, _, kind, _), amount in events.items()
                         if b == book and d == day and kind == PAY), F(0))
            pre_pay = F(100000) - purchases + pay_before
            insist(pre_pay >= 0, (book, day, "cash before trade-day payments"))
            cash = pre_pay + pay_on
            opened = {}
            paid = set()
            for (b, d, sid, kind, ex), amount in events.items():
                if b == book and d <= day:
                    if kind == ENTITLE:
                        opened[sid, ex] = amount
                    else:
                        paid.add((sid, ex))
            open_rights = {k: v for k, v in opened.items() if k not in paid}
            claims = sum(open_rights.values(), F(0))
            equity = sum((qty * close[day, sid] for sid, qty in held.items()), F(0))
            nav = cash + proceeds + claims + equity
            daily[book, day] = (cash, proceeds, claims, equity, nav)
            if day not in (INIT, SIGNAL):
                continue
            states[book, day] = (nav, cash, proceeds, claims)
            active = {sid for (signal, sid), (a, _) in marks.items() if signal == day and a}
            insist(len(active) == 16, (book, day, "active set"))
            for sid in active | set(held):
                holdings[book, day, sid] = (held[sid], marks[day, sid][1])
            insist(sum((qty * marks[day, sid][1] for sid, qty in held.items()), F(0)) == equity,
                   (book, day, "signal valuation"))
            for (sid, origin), amount in open_rights.items():
                rights[book, day, sid, origin] = (plans[origin, sid][0], amount)
    return daily, states, holdings, rights


def compare(repo, lock, raw, full, prefix):
    daily, states, holdings, _ = full
    refs = {name: csv_rows(verify_pin(repo, pin)) for name, pin in lock["checks"].items()}
    reference = keyed(refs["expected_daily.csv"], ("book", "date"), lambda r: tuple(F(r[f]) for f in DAILY_FIELDS))
    insist(daily == reference, ("daily", daily.keys() ^ reference.keys()))
    balances = keyed(refs["balances.csv"], ("model", "signal"), lambda r: (F(r["nav_usd"]), F(r["settled_usd"])))
    insist(balances == {k: v[:2] for k, v in states.items()}, "balances")
    securities = keyed(refs["instruments.csv"], ("model", "signal", "security_id"),
                       lambda r: (int(r["held_shares"]), F(r["mark_usd"])))
    insist(holdings == securities, ("holdings", holdings.keys() ^ securities.keys()))
    orders = keyed(refs["archive_orders.csv"], TRADE, lambda r: (int(r["signed_order"]), int(r["held_at_signal"])))
    trades = keyed(raw["archive_fills.csv"], TRADE, lambda r: (int(r["archived_fill"]), F(r["fill_price_usd"])))
    insist(len(orders) == 67 and orders.keys() == trades.keys(), "orders support")
    insist(all((trades[k][0], positions(trades, k[0], k[1])[k[3]]) == x for k, x in orders.items()),
           "archive order quantities")
    pd, ps, ph, pr = prefix
    insist(len(daily) == 69 and len(pd) == 66 and len(states) == 6 and len(holdings) == 106, "dimensions")
    insist(pd == {k: v for k, v in daily.items() if k[1] <= SIGNAL} and
           (ps, ph, pr) == (states, holdings, full[3]), "physical prior-period equality")


def read_output(path):
    daily = keyed(csv_rows((path/"expected_daily.csv").read_bytes()), ("book", "date"),
                  lambda r: tuple(F(r[f]) for f in DAILY_FIELDS))
    states = keyed(csv_rows((path/"state.csv").read_bytes()), ("model", "signal"),
                   lambda r: tuple(F(r[f"{f}_usd"]) for f in ("nav", "settled", "unsettled", "rights")))
    holdings = keyed(csv_rows((path/"holdings.csv").read_bytes()), ("model", "signal", "security_id"),
                     lambda r: (int(r["held_shares"]), F(r["mark_usd"])))
    rights = keyed(csv_rows((path/"open_rights.csv").read_bytes()), ("model", "signal", "security_id", "origin"),
                   lambda r: F(r["amount_usd"]))
    return daily, states, holdings, rights


def compare_output(path, result):
    daily, states, holdings, dates_and_rights = result
    expected = daily, states, holdings, {k: v[1] for k, v in dates_and_rights.items()}
    for name, a, b in zip(("daily", "states", "holdings", "rights"), read_output(path), expected):
        insist(a == b, (name, path.name, a.keys() ^ b.keys(), next((k for k in a.keys() & b.keys() if a[k] != b[k]), None)))
    proof = keyed(csv_rows((path/"planned_open_rights.csv").read_bytes()),
                  ("model", "signal", "security_id", "origin"), lambda r: (r["scheduled_date"], F(r["amount_usd"])))
    insist(proof == dates_and_rights, ("planned rights", path.name, proof.keys() ^ dates_and_rights.keys()))


def main():
    repo = Path(sys.argv[1]).resolve()
    lock = pinned(repo)
    raw = prepare(repo, lock)
    full, prefix = rebuild(raw, END), rebuild(raw, SIGNAL)
    compare(repo, lock, raw, full, prefix)
    if len(sys.argv) > 2:
        compare_output(Path(sys.argv[2]), full)
        compare_output(Path(sys.argv[3]), prefix)
        print("PASS independent arithmetic equals both published-format runs")
    print("PASS 8 input pins, 2 plan-evidence pins, 4 reference pins and 9 rule pins")
    print("PASS 69/66 rows, 345/330 monetary fields, 6 states, 106 positions and 67 archive-order keys")
    for book in BOOKS:
        key = (book, SIGNAL)
        print(book, SIGNAL, tuple(map(str, prefix[1][key])),
              sum((b, d) == key for b, d, _ in prefix[2]))
    for key, (planned, amount) in sorted(prefix[3].items()):
        print("RIGHT", *key, planned, str(amount))


if __name__ == "__main__":
    main()
