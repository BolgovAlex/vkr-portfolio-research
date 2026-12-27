"""Перекрестная сверка выходов R80. Только опубликованные таблицы"""
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
import importlib.util
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("joint", HERE / "joint.py")
j = importlib.util.module_from_spec(spec)
spec.loader.exec_module(j)
need = j.need
RESULTS = j.HQ / "r80" / "results"


def read(role, name, *key):
    return j.read(RESULTS / role / "output" / (name + ".csv"), *key)


def by_year(role, name, *key):
    result = {}
    for year in j.YEARS:
        part = read(role, name + "_" + year, *key)
        need(all(k[0] == year for k in part) and not result.keys() & part.keys(), name)
        result.update(part)
    return result


def display(value):
    with localcontext() as ctx:
        ctx.prec = 70
        return format(D(value.numerator) / D(value.denominator), ".10f")


def dates_and_prices(folder):
    clock = j.read(folder / "clock.csv", "year", "date")
    daily = by_year("sol_2", "requests", "year", "phase", "date")
    need(len(daily) == 792, "session count")
    for (y, d), row in clock.items():
        check = daily[y, "daily", d]
        need(check["signal"] == row["signal"], y, d)
        for label, other in (("settlement", "settlement_date"), ("release", "available_open")):
            need(row[label] == (check[other] or "OUTSIDE"), y, d, label)
    first = j.read(folder / "orders_grid.csv", *j.SIGNAL)
    prices = by_year("sol_4", "first_session", *j.SIGNAL)
    need(first.keys() == prices.keys(), "first session")
    result = {"1": "PASS", "0": "INITIAL_REFUSAL", "UNKNOWN": "UNKNOWN"}
    for key, row in first.items():
        quote = prices[key]
        for field in ("ordinal", "date", "mark_cents", "close_cents"):
            need(row[field] == quote[field], key, field)
        for side in ("buy", "sell"):
            need(result[row[side+"_ok"]] == quote[side+"_base_status"], key, side)
            need(row[side+"_limit"] == quote[side+"_limit_cents"], key, side)
        need(row["date"] == daily[key[0], "signal", key[1]]["next_trading"], key)
    print("MATCH 756 dated clocks, 1346 opening pairs, 2692 sides")


def positions(folder):
    """Проверка расширенного множества по первому закрытию, событиям и дневным запросам"""
    first = j.read(folder / "orders_grid.csv", *j.SIGNAL)
    marks = read("sol_1", "signals", *j.SIGNAL)
    quotes = by_year("sol_1", "daily", *j.SESSION)
    calls = by_year("sol_2", "requests", "year", "phase", "date")
    stops = read("sol_1", "event_stops", *j.SESSION, "kind")
    events = j.read(j.PANEL / "events.csv", *j.SESSION, "kind")
    need(marks.keys() == first.keys(), "marks")
    need(stops.keys() == {k for k, v in events.items() if v["status"] == "STOP"}, "events")
    blocked = {k[:3] for k in stops}
    held, unresolved = set(), set()
    gaps, groups, stats = {}, defaultdict(Counter), defaultdict(Counter)
    earliest = {}
    for year in j.YEARS:
        day_table = j.read(j.PANEL / f"closes_{year}.csv", *j.SESSION)
        totals = stats[year]
        for (y, d, i), src in sorted(day_table.items()):
            key = y, d, i
            s = src["signal"]
            mark = marks[y, s, i]
            limit = first[y, s, i]
            trade = limit["date"] == d
            active = bool(src["ordinal"])
            before = i in held
            line = quotes.pop(key)
            need(y == year and line["signal"] == s, key)
            need(line["possible_before"] == str(before) and line["active"] == str(active), key)
            need(line["first_session"] == str(trade) and line["status"] == src["status"], key)
            if trade:
                need(mark["possible_before"] == str(before), key, "mark holding")
                need(mark["needed"] == str(active or before), key, "mark use")
                need((mark["status"] == "UNKNOWN") == (not limit["mark_cents"]), key)
                groups[y, "signal", s]["size"] += 1
                if not limit["mark_cents"]:
                    gaps[y, "MARK", s, i] = active or before
                    groups[y, "signal", s]["missing"] += 1
            g = groups[y, "daily", d]
            g["size"] += 1
            g["missing"] += not src["cents"]
            g["event_stop"] += key in blocked
            if key in blocked and before:
                unresolved.add(i)
                totals["stop"] += 1
            attempt = trade and (active or before)
            if attempt:
                side = "buy" if active else "sell"
                verdict = limit[side+"_ok"]
                op = "BUY_TEST" if active else "EXIT_REQUIRED"
                need(line["operation"] == op and line["limit_cents"] == limit[side+"_limit"], key)
                need(line["price_test"] == {"1":"ALLOWED", "0":"REFUSED", "UNKNOWN":"UNKNOWN"}[verdict], key)
                totals[side] += 1
                if active and verdict != "0":
                    held.add(i)
                if not active and verdict == "1" and i not in unresolved:
                    held.remove(i)
            else:
                need(line["operation"] == "NONE", key)
            use = attempt or i in held
            need(line["possible_after"] == str(i in held) and line["needed"] == str(use), key)
            if not src["cents"]:
                gaps[y, "CLOSE", d, i] = use
                if use:
                    earliest.setdefault(y, (d, i))
        held.clear()
        unresolved.clear()
    need(not quotes and calls.keys() == groups.keys(), "full clock")
    for k, c in calls.items():
        g = groups[k]
        need((g["size"], g["missing"], g["event_stop"]) ==
             tuple(int(c[f]) for f in ("requested", "unknown_prices", "event_stop_keys")), k)
    for value, name in ((True, "required_missing"), (False, "optional_missing")):
        rows = read("sol_1", name, "year", "phase", "date", "security_id")
        need(rows.keys() == {k for k, v in gaps.items() if v == value}, name)
    rows = []
    for y, t in sorted(stats.items()):
        gap = [v for k, v in gaps.items() if k[0] == y]
        rows.append((y, t["buy"], t["sell"], t["stop"], len(gap), sum(gap), gap.count(False),
                     *earliest[y]))
    j.write(folder, "coverage.csv", "year active exits stopped missing required optional first_close id", rows)
    print("MATCH price needs, events and requests", len(gaps), sum(gaps.values()))


def payments(folder):
    dates = j.read(folder / "rights.csv", *j.SIGNAL)
    rights = read("sol_3", "intervals", *j.SIGNAL)
    issues = by_year("astra", "issues", *j.SIGNAL)
    basket = read("astra", "baskets", "year", "signal")
    original = j.read(j.HQ / "r80/outcomes.csv", *j.SIGNAL)
    need(original.keys() == rights.keys() == issues.keys(), "outcome keys")
    ends = set()
    for k, row in original.items():
        if row["status"] == "NO_HORIZON":
            ends.add(k[:2])
            need(issues[k]["status"] == rights[k]["status"] == "NO_HORIZON"
                 and not issues[k]["outcome"] and not rights[k]["return_accrued_bp"], k)
        else:
            need(k in dates, k)
    need(len(ends) == 3 and all(basket.pop(k)["status"] == "NO_HORIZON" for k in ends), "cutoff")
    sums = defaultdict(list)
    counts = Counter()
    for key, control in dates.items():
        a, b = issues[key], rights[key]
        for field in ("entry", "exit", "status"):
            need(control[field] == a[field] == b[field], key, field)
        sums[key[:2]].append(F(a["outcome"]) if a["outcome"] else None)
        if control["status"] == "CONDITIONAL":
            need(F(a["outcome"])*10000 == F(b["return_accrued_bp"]), key)
            for x, y in (("accrued", "accrued_usd"), ("paid", "paid_by_exit_usd"),
                         ("available", "available_at_exit_open_usd")):
                need(F(control[x]) == F(b[y]), key, x)
            counts["known"] += 1
            counts["unpaid"] += F(control["accrued"]) != F(control["paid"])
            counts["later"] += F(control["paid"]) != F(control["available"])
        else:
            need(not a["outcome"] and not b["return_accrued_bp"], key)
    need(sums.keys() == basket.keys() and len(sums) == 33, "basket keys")
    for key, values in sums.items():
        need(len(values) == 16, key)
        if None in values:
            need(not basket[key]["outcome"], key)
        else:
            need(F(basket[key]["outcome"]) == sum(values)/20, key)
    print("MATCH 528 intervals, 33 baskets", dict(counts))


def scores(folder):
    scores = read("astra", "common", "year", "signal", "metric")
    dates = read("astra", "dates", "year", "signal", "metric")
    bounds = read("astra", "bounds", "period", "metric")
    need(len(dates) == 66 and len(scores) == 42, "score sizes")
    groups, delta = [], {}
    for metric in ("issues", "basket"):
        for period in (*j.YEARS, "ALL"):
            selected = {k: v for k, v in dates.items() if k[2] == metric and period in (k[0], "ALL")}
            values = []
            for k, r in selected.items():
                lo, hi = F(r["lower_exact"]), F(r["upper_exact"])
                need(lo <= hi and (k in scores) == (r["status"] == "CONDITIONAL"), k)
                if k in scores:
                    gap = F(scores[k]["delta_exact"])
                    need(lo == gap == hi, k)
                    values.append(gap)
                    if metric == "basket":
                        delta[k[:2]] = gap
            n = len(selected)
            low, high = (sum(F(r[t]) for r in selected.values())/n for t in ("lower_exact", "upper_exact"))
            b = bounds[period, metric]
            need(low == F(b["lower_exact"]) and high == F(b["upper_exact"]), period, metric)
            need(len(values) == int(b["complete"]) and n == int(b["dates"]), period, metric)
            groups.append((period, metric, len(values), display(sum(values)/len(values)), n,
                           display(low), display(high)))
    j.write(folder, "comparison.csv", "year metric complete mean_bp dates lower_bp upper_bp", groups)
    mean = sum(delta.values())/len(delta)
    affected = []
    for (y, s), v in sorted(delta.items()):
        removed = (sum(delta.values())-v)/(len(delta)-1)
        affected.append((y, s, display(v), display(removed), display(removed-mean)))
    j.write(folder, "influence.csv", "year signal delta_bp without_bp shift_bp", affected)
    print("MATCH common scores and ranges", len(delta), len(groups))


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    dates_and_prices(folder)
    positions(folder)
    payments(folder)
    scores(folder)
