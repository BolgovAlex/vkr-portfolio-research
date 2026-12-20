"""Приемка R18 на сохраненных данных, без новых решений портфеля"""
import argparse
import csv
import hashlib
import io
import json
import subprocess
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PINS = json.loads((HERE / "inputs.json").read_bytes())
HQ = "research/hq_reviews/r18"
POLICY = "research/mop_dynamic_policy"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def check_trees():
    for name, item in PINS["trees"].items():
        folder, commit = item["folder"], item["commit"]
        require(git("merge-base", PINS["base_main"], commit) == PINS["start"], name)
        require(git("rev-list", "--reverse", PINS["start"]+".."+commit).splitlines()[0]
                == item["protocol"], name)
        git("merge-base", "--is-ancestor", commit, "HEAD")
        require(git("rev-parse", commit+":"+folder) == item["tree"] ==
                git("rev-parse", "HEAD:"+folder), name)
        git("diff", "--exit-code", "HEAD", "--", folder)
        require(all(p.startswith(folder+"/") for p in
                    git("diff", "--name-only", PINS["start"], commit).splitlines()), name)


def read(source, file):
    base = PINS["trees"][source]["folder"] if source in PINS["trees"] else source
    path = base + "/" + file + ".csv"
    raw = (ROOT / path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PINS["sha256"][path], path)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def index(rows, *keys):
    data = {}
    for row in rows:
        key = tuple(row[k] for k in keys)
        require(key not in data, key)
        data[key] = row
    return data


def statuses(stock, name):
    return tuple("EXCESS" if x < 0 else "OK" for x in (stock, name, min(stock, name)))


def daily_checks():
    days = index(read("A27", "output/daily"), "book", "date")
    positions = index(read("A27", "output/positions"), "book", "date", "security_id")
    totals = defaultdict(list)
    for (book, day, _), row in positions.items():
        key = book, day
        nav, q = D(row["archive_nav_usd"]), int(row["quantity"])
        require(q >= 0 and nav == D(days[key]["archive_nav_usd"]), key)
        value = q * D(row["mark_usd"]) if q else D(0)
        slack = nav / 10 - value
        require(value == D(row["equity_usd"]) and slack == D(row["name_slack_usd"])
                and row["status"] == statuses(slack, slack)[0], key)
        if q:
            require(value > 0, key)
            totals[key].append(value)
    union = index(read("A27", "output/union_days"), "date")
    calendar = sorted(d for d, in union)
    require(len(calendar) == 253 and calendar[0] == "2020-01-02" and
            calendar[-1] == "2020-12-31" and set(days) == set(product("HBM", calendar)), "даты")
    fields = ("stock_status", "name_status", "either_status")
    for day in calendar:
        for book in "HBM":
            key = book, day
            row, values = days[key], totals[key]
            nav, equity = D(row["archive_nav_usd"]), sum(values)
            require(row["proof"] == "exact" and row["initial"] == "0" and nav > 0 and
                    len(values) == int(row["archive_position_count"]) and
                    equity == D(row["archive_equity_usd"]), key)
            stock, name = nav * 4 / 5 - equity, nav / 10 - max(values)
            require(stock == D(row["stock_slack_usd"]) and
                    name == D(row["minimum_known_name_slack_usd"]) and
                    statuses(stock, name) == tuple(row[k] for k in fields), key)
        for k in fields:
            excess = any(days[b, day][k] == "EXCESS" for b in "HBM")
            require(union[day,][k] == ("EXCESS" if excess else "OK"), (day, k))
    return calendar, days


def windows():
    calendar, days = daily_checks()
    signals = index(read(HQ, "close"), "model", "execution")
    events = index((r for r in read("A27", "output/new_excess") if r["constraint"] == "either"
                    and r["between_after_ok_package"] == "1"), "book", "date")
    matched = set()
    result = []
    for book in "HBM":
        starts = [i for i, d in enumerate(calendar) if days[book, d]["execution_session"] == "1"]
        require(len(starts) == 12 and starts[0] == 0, book)
        for i, end in zip(starts, starts[1:]+[len(calendar)]):
            dates = calendar[i:end]
            packet = signals[book, dates[0]]
            require(packet["signal"] == (calendar[i-1] if i else "2019-12-31"), packet)
            bad = [days[book, d]["either_status"] == "EXCESS" for d in dates]
            require(int(packet["close_ok"]) == int(not bad[0]), packet)
            starts_bad = [j for j in range(1, len(bad)) if bad[j] and not bad[j-1] and not bad[0]]
            interior = [dates[j] for j in starts_bad if days[book, dates[j]]["signal"] == "0"]
            for d in interior:
                require(events[book, d]["previous_first_close"] == dates[0], (book, d))
                matched.add((book, d))
            result.append(dict(book=book, signal=packet["signal"], first_close=dates[0],
                               last_close=dates[-1], sessions=len(dates), first_ok=int(not bad[0]),
                               last_ok=int(not bad[-1]), excess_sessions=sum(bad),
                               first_excess=dates[bad.index(True)] if any(bad) else "",
                               all_ok=int(not any(bad)), missed_by_endpoints=int(
                                   not bad[0] and not bad[-1] and any(bad)),
                               transitions_after_ok_first_close=len(starts_bad),
                               non_signal_transitions_after_ok_first_close=len(interior)))
    require(len(signals) == len(result) == 36 and matched == set(events), "пакеты и переходы")
    return result


def bounds(q_a, q_b, volume):
    # На каждом участке разность линейна, после насыщения равна нулю
    cuts = (0, q_a, q_b) if volume is None else (volume // 10000,)
    values = [max(q_a-k, 0) - max(q_b-k, 0) for k in cuts]
    return min(values), max(values)


def auction():
    keys = defaultdict(dict)
    volumes = {}
    for row in read("research/hq_reviews/r17", "volume_2019_2020"):
        series = row["series"]
        if row["year"] != "2020" or series not in ("A", "B"):
            continue
        key = row["security_id"], row["lag"]
        q = int(row["lag_volume"]) if row["lag_volume"] else None
        require(series not in keys[key] and volumes.setdefault(key, q) == q, key)
        keys[key][series] = max(0, int(row["signed_order"]))
    def edge(key, vol):
        return bounds(keys[key].get("A", 0), keys[key].get("B", 0), vol)
    base = [sum(edge(k, v)[i] for k, v in volumes.items()) for i in (0, 1)]
    raw = index(read("A26", "shares_date_2020_03_30"), "cusip", "lag")
    identity = index(read(POLICY+"/a20_r14b", "lag_2020"), "security_id", "lag")
    target, = [k for k in raw if identity[k]["earlier_symbol"] == "EXPD"]
    require(identity[target]["identity_status"] == "s04_three_point_model_consistent"
            and int(identity[target]["nasdaq_q_closing_shares"]) == volumes[target], target)
    changes = []
    for k, v in sorted(volumes.items()):
        if v is None:
            continue
        before, after = edge(k, v), edge(k, None)
        lo, hi = [base[i] + after[i] - before[i] for i in (0, 1)]
        if k[1] == "2020-03-30":
            require(hi == int(raw[k]["withdrawn_edge"]) and int(raw[k]["observed_Q"]) == v, k)
        if hi > 0:
            changes.append(dict(security_id=k[0], lag=k[1], volume=v, original_min=base[0],
                                original_max=base[1], revised_min=lo, revised_max=hi,
                                expd_s04=int(k == target)))
    expd, = [r for r in changes if r["expd_s04"]]
    require(len(keys) == 144 and len(raw) == 5 and len(changes) == 2, "A-B")
    for r in read(HQ, "checks"):
        if r["series"] == "A-B":
            side = r["unit"].split("_")[1]
            require(r["security_id"] == target[0] and int(r["changed"]) == expd["revised_"+side]
                    and int(r["reference"]) == expd["original_"+side], side)
    thresholds = read("A26", "shares_thresholds")
    require(len(thresholds) == 36 and all(r["opposite"] == r["loss"] for r in thresholds),
            "порог знака")
    for group, maximum in (("key", 7), ("cusip", 5), ("lag", 4)):
        n = [int(r["loss"]) for r in thresholds if r["grouping"] == group]
        require((len(n), min(n), max(n)) == (12, 1, maximum), group)
    signs = Counter((r["share_sign"], r["usd_sign"]) for r in read("A26", "usd_bounds"))
    require(signs == {("positive", "positive"): 8, ("positive", "non_strict"): 4,
                      ("crosses_zero", "non_strict"): 132}, "USD")
    return changes


def save(name, rows, write):
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    raw = out.getvalue().encode()
    file = HERE / (name+".csv")
    if write:
        file.write_bytes(raw)
    require(file.read_bytes() == raw, name)
    print(name, len(rows), hashlib.sha256(raw).hexdigest())


def dividends():
    rights = index((r for r in read("A27", "output/witnesses") if r["witness"] == "CAG"), "book")
    shifts = index(read("D23", "cag_cd"), "shift_sessions")
    control = index((r for r in read(HQ, "checks") if r["unit"] == "USD"), "series")
    initial, moved = shifts["0",], shifts["1",]
    for book, series in (("H", "C"), ("M", "D")):
        row = rights[book,]
        q = int(row["units_before_ex"])
        value = q * D("0.2125")
        require(row["date"] == initial["assumed_ex_date"] == "2020-08-03" and
                row["security_id"] == initial["security_id"] and
                q == -int(row["signed_fill"]) == int(initial[series+"_units"]) and
                value == D(row["specific_entitlement_usd"]) == D(initial[series+"_gross_usd"])
                == D(control[series,]["reference"]) and D(moved[series+"_gross_usd"]) == 0, book)
    pair = index(read("D23", "pair_budgets"), "series_left", "series_right", "budget_at_most")
    cd = pair["C", "D", "1"]
    delta = D(moved["C_minus_D_usd"]) - D(initial["C_minus_D_usd"])
    require(moved["assumed_ex_date"] == moved["record_date"] == "2020-08-04" and
            D(cd["central_difference_usd"]) + delta == D(cd["maximum_difference_usd"]) ==
            D(control["C-D",]["changed"]) == D("6.49"), "CAG")
    flips = read("D23", "pair_sign_reversals")
    require(len(flips) == 4 and {(r["series_left"], r["series_right"]) for r in flips} ==
            {("C", "D")} and sum(r["chronology_consistent"] == "YES" for r in flips) == 2,
            "одиночные сдвиги")
    cash = index(read(HQ, "cash"), "series", "signal")
    scenarios = index(read("D23", "cash_summary"), "series", "signal", "scope")
    require(len(scenarios) == 72 and len(cash) == 36, "касса")
    for (series, date), row in cash.items():
        for scope, budget, worst in (("ALL", 2, "-50.409580"), ("CONSISTENT", 3, "-3.629580")):
            item = scenarios[series, date, scope]
            require(item["status"] == "COMPLETE" and D(item["initial_cash_after_reserve_usd"])
                    == D(row["cash_after_reserve_usd"]), (series, date))
            low = D(item["combined_min_reserve_usd"])
            if (series, date) == ("B", "2020-11-30"):
                require(low == D(worst) and int(item["first_budget_negative_for_any_delay"])
                        == budget, scope)
            else:
                require(low >= 0, (series, date))


def frontier(row):
    # При одинаковом правом крае важна включенность самой границы
    if row["status"] == "STOP":
        return -1, 0
    return Fraction(row["alpha_supremum"]), int(row["alpha_supremum_attained"])


def sales():
    rows = read("N5", "results/frontiers")
    grid = index(rows, "model", "signal", "rule", "prices", "rho_bp", "hypothesis")
    require(Counter(r["status"] for r in rows) == {"FULL": 168, "REDUCED": 252, "STOP": 348}, "N5")
    packets = {(r["model"], r["signal"], "archive") for r in read(HQ, "close")}
    packets.update({(b, d, "hold") for b, d, _ in packets if b == "M"})
    require(len(packets) == 48, "пакеты N5")
    result = []
    for stress in ("0", "1", "10", "100"):
        stats = Counter()
        for packet, price in product(sorted(packets), ("mark", "limit")):
            key = packet + (price, stress)
            first, second = [frontier(grid[key+(h,)]) for h in ("I", "II")]
            require(first <= second, key)
            stats["I"] += first[0] >= 0
            stats["II"] += second[0] >= 0
            stats["restored"] += first[0] < 0 <= second[0]
            stats["expanded"] += first[0] >= 0 and first < second
        result.append(dict(rho_bp=stress, pairs=96, **stats,
                           unchanged=96-stats["restored"]-stats["expanded"]))
    return result


def precision():
    trades, holds = read("M5", "trades"), read("M5", "holds")
    require(Counter(r["status"] for r in trades) == {"IMPOSSIBLE": 500, "BOUNDED": 1108}, "M5")
    bounded = [r for r in trades if r["status"] == "BOUNDED"]
    lower = min(bounded, key=lambda r: D(r["lower"]))
    upper = min(bounded, key=lambda r: D(r["upper"]))
    require(lower["row_id"] == "T1451" and upper["row_id"] == "T0628" and
            upper["attained"] == "YES" and D("1.20974e-14") <= D(lower["lower"]) <=
            D(upper["upper"]) <= D("2.34701e-13"), "внешние границы")
    exact = [r for r in holds if r["current"] == "exact"]
    require(len(holds) == 176 and len(exact) == 88 and all(
            r["status"] == "ZERO" and r["side"] == "down" and r["attained"] == "NO"
            for r in exact), "удержание")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", action="store_true")
    write = cli.parse_args().write
    check_trees()
    dividends()
    precision()
    for label, fn in (("windows", windows), ("auction", auction), ("sales", sales)):
        save(label, fn(), write)
    print("PASS R18")
