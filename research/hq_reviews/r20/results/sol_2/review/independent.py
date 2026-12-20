"""Независимая сверка суммированием префиксов, без импорта модуля Sol 2."""
from collections import Counter
import csv
from fractions import Fraction as F
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys


HERE = Path("research/hq_reviews/r20")
MODULE = HERE / "results/sol_2"
HQ = "908fab4ccc6e0c4f2e26636b59968602659f3984"
SNAPSHOT = "433362e8fea0d27babcfe911b8fc1ef291032bb1"
NAMES = ("calendar.csv", "archive_fills.csv", "marks.csv", "expected_cost.csv", "expected_events.csv")
OUTPUTS = ("archive_settled_usd", "archive_unsettled_usd", "archive_rights_usd",
           "archive_equity_usd", "archive_nav_usd")
TRADE = ("model", "signal", "execution", "security_id")
EVENT = ("model", "date", "security_id", "type", "origin")
MARK = ("book", "date", "security_id")


def rows(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def index(table, keys):
    result = {}
    for row in table:
        key = tuple(row[name] for name in keys)
        assert key not in result, key
        result[key] = row
    return result


def sources(repo, names):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args])
    manifest = json.loads((repo / MODULE / "inputs.json").read_bytes())
    assert manifest["assignment_commit"] == HQ and manifest["prefix_commit"] == SNAPSHOT
    assert set(manifest["inputs"]) == set(NAMES)
    assert set(manifest["reference"]) == {"expected_daily.csv"}
    released = {r["path"]:r for r in rows(git("show", f"{SNAPSHOT}:{HERE}/prefix_files.csv"))}
    raw = {}
    for name in names:
        pin = (manifest["inputs"] | manifest["reference"])[name]
        address = f"{SNAPSHOT}:{HERE}/prefix/{name}"
        assert pin["path"] == f"{HERE}/prefix/{name}" and pin["revision"] == SNAPSHOT, name
        assert git("rev-parse", address).decode().strip() == pin["git_blob"], name
        assert git("rev-parse", f"{HQ}:{pin['path']}").decode().strip() == pin["git_blob"], name
        data = git("show", address)
        assert sha256(data).hexdigest() == pin["sha256"] == released[name]["sha256"], name
        assert len(rows(data)) == int(released[name]["rows_or_top_keys"]) == pin["rows"], name
        raw[name] = data
    return raw


def reconstruct(raw):
    dates = [r["date"] for r in rows(raw["calendar.csv"])]
    assert len(dates) == len(set(dates)) == 23
    dates = sorted(dates)
    assert (dates[:2], dates[-2:]) == (["2019-12-31","2020-01-02"], ["2020-01-31","2020-02-03"])
    fills = index(rows(raw["archive_fills.csv"]), TRADE)
    costs = index(rows(raw["expected_cost.csv"]), TRADE)
    assert fills.keys() == costs.keys()
    marks = index(rows(raw["marks.csv"]), MARK)
    events = index(rows(raw["expected_events.csv"]), EVENT)
    used = set()
    answer = {}
    metrics = {}
    for book in "HBM":
        trade = []
        for k,r in fills.items():
            if k[0] != book:
                continue
            signal, when, sid = k[1:]
            q = F(r["archived_fill"])
            fee = F(costs[k]["commission_usd"])
            price = F(r["fill_price_usd"])
            assert dates[dates.index(signal) + 1] == when
            assert fee >= 0 and price > 0 and q.denominator == 1
            if q != 0:
                trade.append((when, sid, int(q), price, fee))
        all_ids = {t[1] for t in trade}
        def shares(day, prior=False):
            return {sid:sum(q for d,s,q,_,_ in trade if s == sid and (d < day if prior else d <= day))
                    for sid in all_ids}

        claims, payouts = {}, {}
        # Суммируем префиксы обеих лент с отдельной проверкой полного ключа права
        for (m,day,sid,kind,ex), r in events.items():
            if m != book:
                continue
            assert day in dates and ex in dates and F(r["amount_usd"]) > 0
            assert kind in ("dividend_entitlement", "dividend_payment")
            k = (sid, ex)
            target = claims if kind == "dividend_entitlement" else payouts
            assert k not in target, k
            target[k] = (day, F(r["amount_usd"]))
            if target is claims:
                assert day == ex and shares(day, prior=True)[sid] > 0
        for right, (payday, amount) in payouts.items():
            assert right in claims and claims[right][0] <= payday and claims[right][1] == amount

        stats = {"fills": len(trade), "accruals": len(claims), "payments": len(payouts), "marks": 0}
        for day in dates:
            current = shares(day)
            assert all(q >= 0 for q in current.values())
            buys_prior = sum(q*p+f for d,s,q,p,f in trade if q>0 and d<day)
            buys_today = sum(q*p+f for d,s,q,p,f in trade if q>0 and d==day)
            pay_prior = sum(a for d,a in payouts.values() if d<day)
            available = F(100000)-buys_prior+pay_prior
            assert buys_today <= available, (book, day, buys_today, available)
            paid_today = sum(a for d,a in payouts.values() if d==day)
            settled = available - buys_today + paid_today
            pending = sum(-q*p-f for d,s,q,p,f in trade if q<0 and d<=day)
            assert all(d=="2020-02-03" and -q*p>=f for d,s,q,p,f in trade if q<0)
            receivables = sum(a for d,a in claims.values() if d<=day)-sum(a for d,a in payouts.values() if d<=day)
            marked = 0
            for sid,q in current.items():
                if q==0:
                    continue
                key = (book, day, sid)
                price = F(marks[key]["mark_usd"])
                assert price > 0
                used.add(key)
                stats["marks"] += 1
                marked += q*price
            answer[book, day] = (settled, pending, receivables, marked, settled+pending+receivables+marked)
        metrics[book] = stats
    assert used == set(marks)
    return answer, metrics


def compare(want, data):
    actual = index(rows(data), ("book", "date"))
    assert actual.keys() == want.keys(), actual.keys() ^ want.keys()
    for key, amounts in want.items():
        assert list(actual[key]) == ["book","date",*OUTPUTS], key
        got = tuple(F(actual[key][column]) for column in OUTPUTS)
        assert got == amounts, (key, got, amounts)


if __name__ == "__main__":
    repo = Path(sys.argv[1]).resolve()
    pinned = sources(repo, (*NAMES, "expected_daily.csv"))
    want, metrics = reconstruct(pinned)
    compare(want,pinned["expected_daily.csv"])
    tally = Counter()
    for book, counts in metrics.items():
        tally.update(counts)
        print(book, counts, "terminal", tuple(map(str, want[book,"2020-02-03"])))
    assert dict(tally) == {"fills":67,"accruals":8,"payments":5,"marks":660}
    print("PASS 6 pins, 69 valuations and 345 exact money fields against reference")
    if len(sys.argv)==3:
        compare(want, Path(sys.argv[2]).read_bytes())
        print("PASS independent arithmetic against published output")
