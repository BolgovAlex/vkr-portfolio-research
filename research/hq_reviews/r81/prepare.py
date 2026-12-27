"""Входы по датам R81. Только производные данные и два вымышленных примера"""
from collections import defaultdict
import csv
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
F = HQ / "r79"
PANEL = HQ / "r80" / "panel"


def need(ok):
    if not ok:
        raise ValueError("STOP")


def rows(path):
    with path.open(newline="") as file:
        return list(csv.DictReader(file))


def save(path, data):
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    path.write_text(text + "\n")


def grid(dest):
    codes = defaultdict(dict)
    for r in rows(F / "shared/active.csv"):
        key = r["year"], r["signal"]
        idx = int(r["ordinal"])
        need(idx not in codes[key])
        codes[key][idx] = r["security_id"]
    marks = set()
    for r in rows(PANEL / "marks.csv"):
        if not r["ordinal"]:
            continue
        key = r["year"], r["signal"]
        idx = int(r["ordinal"])
        need(codes[key][idx] == r["security_id"] and (key, idx) not in marks)
        need(r["status"] == "CONDITIONAL" and r["reason"] == "OK"
             and r["rows"] == "1" and int(r["cents"]) > 0)
        marks.add((key, idx))
    need(marks == {(k, i) for k in codes for i in range(1, 17)} and len(marks) == 576)
    print("MATCH 576 dated active marks to forecast keys")
    times = defaultdict(list)
    for r in rows(PANEL / "calendar.csv"):
        if r["trading"] == "1":
            times[r["year"]].append(r["date"])
    info = json.loads((F / "signal_link/compatible.json").read_bytes())
    hashes = {}
    for r in rows(F / "shared/matrices.csv"):
        key = r["year"], r["signal"], r["method"], r["mode"]
        need(key not in hashes)
        hashes[key] = r["sha256"]
    need(len(hashes) == 144 and len(info) == len(codes) == 36)
    signals = [(r["year"], r["signal"]) for r in rows(F / "decision_dates.csv")]
    need(sorted(codes) == signals and len(signals) == 36)
    schedule, matrices = [], {}
    for j, (year, s) in enumerate(signals):
        v = info.pop(s)
        ids = [codes[year, s][k] for k in range(1, 17)]
        need(v["signal"] == s and ids == v["ids"] and len(set(ids)) == 16)
        need(v["training_dates"] == [v["intervals"][0][0], v["intervals"][-1][0]])
        need(v["last_train_exit"] == v["intervals"][-1][2] < s)
        grid = v["ranks"]
        need(len(grid) == 60 and all(len(row) == 16 for row in grid))
        need(all(sorted(col) == list(range(1, 61)) for col in zip(*grid)))
        days = times[year]
        need(len(days) == 253 and days == sorted(set(days)))
        first = days[days.index(s) + 1]
        end = signals[j + 1][1] if j % 12 != 11 else days[-1]
        need(s < first <= end)
        schedule.append([year, s, first, end, j % 12 + 1, int(v["replaced"])])
        snapshots = {}
        for method in ("history", "boosted_market"):
            doc = {k: v[k] for k in ("signal", "ids", "training_dates", "last_train_exit", "intervals")}
            doc.update(weight="1/60", ranks=[[(k - .5) / 60 for k in row] for row in grid],
                       forecasts={method: v["forecasts"][method]})
            digest = {mode: hashes.pop((year, s, method, mode)) for mode in ("separate", "once")}
            snapshots[method] = {"forecast": doc, "matrix_sha256": digest}
        matrices[s] = snapshots
    need(not hashes and not info)
    with (dest / "schedule.csv").open("x", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(["year", "signal", "next_session", "end", "slot", "replaced"])
        out.writerows(schedule)
    for y in times:
        save(dest / f"signals_{y}.json", {s: matrices[s] for a, s in signals if a == y})
    print("MATCH 36 keys, 72 snapshots, 144 references")


def fixtures(dest):
    codes = [f"CUSIP.ZZ{i:07}" for i in range(1, 18)]
    old, active = codes[-1], codes[:-1]
    cases = []
    for j, (s, day) in enumerate([("2018-12-31", "2019-01-02"), ("2019-01-31", "2019-02-01")]):
        rng = random.Random(273 + j)
        columns = [rng.sample(range(1, 61), 60) for _ in active]
        d = date.fromisoformat(s) - timedelta(days=200)
        spans = [[(d + timedelta(days=3*k+t)).isoformat() for t in (0, 1, 4)] for k in range(60)]
        doc = dict(signal=s, ids=active, weight="1/60", training_dates=[spans[0][0], spans[-1][0]],
                   last_train_exit=spans[-1][2], intervals=spans,
                   ranks=[[(v - .5) / 60 for v in row] for row in zip(*columns)],
                   forecasts={m: [[-.15, c, .18] for _ in active]
                              for m, c in (("history", .01), ("boosted_market", .02))})
        stock = {old: 10, active[0]: 2} if j else {}
        cash = 100_000_000 if j else 100_000_000_000
        rights = [dict(security_id=old, origin="2019-01-25", planned=day, amount_micro=2_000_000)] if j else []
        ids = codes if j else active
        account = dict(date=s, cash_micro=cash, unsettled=[], stock=stock, rights=rights,
                       marks_cents={k: 1000 for k in stock}, nav_micro=222_000_000 if j else cash)
        targets = {k: {"shares": 0, "rule": "CELL"} for k in ids}
        targets[active[0]]["shares"] = 12 if j else 30
        prices = {k: 1000 for k in ids}
        events = []
        if j:
            prices[old] = 951
            prices[active[0]] = 1050
            for i, amount in ((old, "0.125"), (active[0], "0")):
                events.append(dict(year="2019", signal=s, date=day, security_id=i, trading="1",
                                   kind="dividends", rows="1", status="CONDITIONAL", cash_usd=amount,
                                   ratio="", scheduled=day))
        cases.append(dict(label="SYNTHETIC", year="2019", signal=s, date=day, account=account,
                          document=doc, ids=ids, marks_cents={i: 1000 for i in ids}, prices_cents=prices,
                          targets=targets, events=events))
    save(dest / "artificial.json", cases)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir()
    for line in (HERE / "source.sha256").read_text().splitlines():
        sha, name = line.split("  ")
        need(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == sha)
    grid(folder)
    fixtures(folder)
