"""Сверка статических выходов пяти ролей без передачи состояния рынка в программу"""
from fractions import Fraction
import json
from pathlib import Path
import sys
import csv

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
sys.path.insert(0, str(HERE))
from timeline import need, PANEL, write, read

R = HQ / "r81"
YEARS = ("2019", "2020", "2021")


def table(role, file, *keys):
    path = R / "results" / role / "output" if role else PANEL
    data = {}
    years = YEARS if "{}" in file else ("",)
    for year in years:
        for row in read(path / (file.format(year)+".csv")):
            key = tuple(row[f] for f in keys)
            need(key not in data and (not year or year == row["year"]), role, file, key)
            data[key] = row
    return data


def decisions(out):
    astra = table("astra", "matrices", "year", "signal", "model", "mode")
    markowitz = table("sol_1", "matrices", "year", "signal", "interpolation")
    rows = []
    for year in YEARS:
        path = R / "shared" / f"signals_{year}.json"
        data = json.loads(path.read_bytes())
        need(len(data) == 12, year)
        for signal, block in sorted(data.items()):
            lows = {"H": [], "B": []}
            ranks, flags = [], set()
            for mode in ("separate", "once"):
                m = markowitz.pop((year, signal, mode))
                need(m["status"] == "OK" and m["positive_definite"] == "True", signal)
                need(m["leading_signs"].split() == ["1"]*16, signal, mode)
                ranks.append(int(m["rank"]))
                for model, method in (("H", "history"), ("B", "boosted_market")):
                    k = astra.pop((year, signal, model, mode))
                    target = block[method]["matrix_sha256"][mode]
                    need(k["sha256"] == k["expected"] == target and k["method"] == method, signal)
                    if model == "H":
                        need(m["sha256"] == m["expected_sha256"] == target, signal, mode)
                    lows[model].append(Fraction(k["minimum_exact"]))
                    flags.add(k["replaced"])
            low_h, low_b = min(lows["H"]), min(lows["B"])
            need(min(ranks) == 16 and low_h > 0 and low_b > 0, year, signal)
            need(flags == {str(int(signal == "2021-08-31"))}, year, signal)
            rows.append((year, signal, min(ranks), low_h, low_b, flags.pop()))
    need(not astra and not markowitz and len(rows) == 36, "signal coverage")
    write(out, "signals", "year signal min_rank min_H_exact min_B_exact replaced", rows)
    print("MATCH 144 Kelly hashes, 72 Markowitz hashes and 36 signal checks")


def accounts(out):
    field = ("year", "date")
    static = table("sol_2", "static_{}", *field)
    timing = table("sol_4", "settlement_dates", *field)
    values = table("sol_4", "one_share_{}", *field, "security_id")
    clocks = {}
    for r in read(out / "access.csv"):
        key = r["year"], r["date"]
        day, sale = static.pop(key), timing.pop(key)
        need(day["signal"] == sale["signal"], key, "signal")
        need(r["t2"] == day["settlement"] == sale["settlement_date"], key, "T+2")
        need(r["release"] == day["release_open"] == sale["release"], key, "open")
        need(r["days"] == sale["elapsed_days"] and r["sessions"] == sale["elapsed_sessions"], key)
        need(day["active_keys"] == sale["active_keys"] == "16", key)
        need(int(day["unknown_price_keys"]) + int(r["prices"]) == 16, key)
        need(day["unsupported_event_keys"] == r["active_stops"], key)
        need(day["static_ready"] == str(r["conditions"] == "COMPLETE"), key)
        clocks[key] = r
    need(not static and not timing and len(clocks) == 756, "coverage")
    total = known = 0
    for year in YEARS:
        for r in read(PANEL / f"closes_{year}.csv"):
            if not r["ordinal"]:
                continue
            key = year, r["date"]
            a = values.pop((*key, r["security_id"]))
            need(a["signal"] == r["signal"] and a["release"] == clocks[key]["release"], key)
            need(a["close_cents"] == r["cents"] and a["price_status"] == r["status"], key)
            total += 1
            if r["cents"]:
                known += 1
                q = int(r["cents"])
                need(int(a["fee_micro"]) == 3*q and int(a["net_micro"]) == 9997*q, key)
                if clocks[key]["days"]:
                    need(int(a["usd_days_micro"]) == 9997*q*int(clocks[key]["days"]), key)
            else:
                need(not a["net_micro"] and not a["fee_micro"], key)
    need(not values and total == 12096, "daily prices")
    print("MATCH 756 daily requests, sales", known, "of", total)


def rights(out):
    keys = ("year", "date", "security_id", "kind")
    events = table(None, "events", *keys)
    checks = table("sol_3", "waits_{}", *keys)
    need(checks.keys() == events.keys(), "events")
    for k, event in events.items():
        need(event["status"] == checks[k]["source_status"], k)
        if event["status"] != "CONDITIONAL":
            need(checks.pop(k)["status"] == "STOP", k)
    n = 0
    for row in read(out / "terms.csv"):
        k = row["year"], row["date"], row["security_id"], "dividends"
        check = checks.pop(k)
        need(check["status"] == "OK", k)
        need((check["pay_date"] or check["pay_status"]) == row["payment"], k)
        need((check["open_date"] or check["open_status"]) == row["available"], k)
        if row["available"] != "OUTSIDE":
            n += 1
            need(check["open_calendar_days"] == row["calendar_days"], k)
            need(Fraction(check["open_usd_calendar_days_per_share"]) ==
                 Fraction(row["usd_days_per_share"]), k)
    need(not checks, "unmatched events")
    print("MATCH", len(events), "events and", n, "in-period releases")


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    accounts(folder)
    rights(folder)
    decisions(folder)
