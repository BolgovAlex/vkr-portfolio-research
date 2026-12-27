"""Входы сборки за 2020 год и передача закрытых счетов для проверки интерфейсов"""
from collections import Counter
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as c


def accounts(folder):
    record = c.HERE / "record"
    receipt = json.loads((record / "status.json").read_text())
    c.require(receipt["result"] == "COMPLETE_CONDITIONAL" and receipt["last_complete"] == c.END, "BOUNDARY")
    held = c.read(record / "positions.csv")
    balances = c.read(record / "daily.csv")
    signals = c.index((r for r in c.read(c.HQ / "r25/results/sol_1/output/marks.csv")
                       if r["signal"] == c.END), "security_id")
    for m in c.MODELS:
        row, = [r for r in balances if r["model"] == m and r["date"] == c.END]
        pos = c.index((r for r in held if r["model"] == m and r["date"] == c.END), "security_id")
        stock = {i: int(r["shares"]) for (i,), r in pos.items()}
        marks = {i: int(r["cents"]) for (i,), r in pos.items()}
        rights = [dict(security_id=i, origin=ex, planned=plan, amount_micro=v)
                  for i, ex, plan, v in receipt["open_rights"][m]]
        equity = sum(stock[i] * marks[i] * 10000 for i in stock)
        cash, nav = int(row["cash_micro"]), int(row["nav_micro"])
        c.require(equity == int(row["equity_micro"]) and all(
            signals[i,]["admission"] == "CONDITIONAL" and c.units(signals[i,]["mark_usd"], 100) == marks[i]
            for i in stock), m, "HANDOFF_MARK")
        c.require(not int(row["unsettled_micro"]) and not receipt["unfilled_exits"][m]
                  and equity + cash + sum(r["amount_micro"] for r in rights) == nav, m, "HANDOFF_NAV")
        state = dict(model=m, date=c.END, cash_micro=cash, unsettled=[], stock=stock,
                     marks_cents=marks, nav_micro=nav, rights=rights)
        (folder / (m + ".json")).write_text(json.dumps(state, sort_keys=True, indent=2) + "\n")


def schedule(folder):
    grid = c.calendar()
    universe = c.index(c.read(c.HQ / "r25/inputs/universe.csv"), "signal", "security_id")
    data = c.HQ / "r25/results"
    prices = c.index(c.read(data / "terra_a/closes.csv"), "signal", "date", "security_id")
    coverage = c.index(c.read(data / "terra_b/final/coverage.csv"), "signal", "date", "security_id")
    all_keys = {(s,d,i) for s,(dates,ids) in grid.items() for d in dates for i in ids}
    c.require(set(prices) == set(coverage) == all_keys, "INPUT_GRID")
    events = c.read(data / "terra_b/final/events.csv")
    counts = Counter((r["signal"],r["date"],r["security_id"]) for r in events)
    c.require(set(counts) <= all_keys and all(int(coverage[k]["event_rows"]) == counts[k] for k in all_keys),
              "EVENT_GRID")
    c.require(not c.read(data / "terra_b/final/off_grid_events.csv"), "OFF_GRID")
    marks = c.index(c.read(data / "sol_1/output/marks.csv"), "signal", "security_id")
    c.require(set(marks) == set(universe), "MARKS")
    with (folder / "windows.csv").open("w", newline="") as stream:
        w = csv.writer(stream, lineterminator="\n")
        w.writerow("signal execution end sessions active known keys mark_gaps close_gaps active_close_gaps events unsupported active_unsupported".split())
        for s, (dates, ids) in grid.items():
            active = {i for i in ids if universe[s,i]["active"] == "1"}
            missing = [i for d in dates for i in ids if prices[s,d,i]["admissible"] != "OK"]
            rows = [r for r in events if r["signal"] == s]
            issues = [r["security_id"] for r in rows if r["usability"] != "CONDITIONAL"]
            w.writerow([s, dates[0], dates[-1], len(dates), len(active), len(ids), len(ids)*len(dates),
                        sum(marks[s,i]["admission"] != "CONDITIONAL" for i in ids),
                        len(missing), sum(i in active for i in missing), len(rows), len(issues),
                        sum(i in active for i in issues)])


if __name__ == "__main__":
    c.pins()
    out = Path(sys.argv[1])
    out.mkdir()
    schedule(out)
    accounts(out)
