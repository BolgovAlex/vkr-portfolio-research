"""R99. Связь между ценой последней акции, кассой и разностью капиталов"""

import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import accumulate
from pathlib import Path

R = Path(__file__).resolve().parents[1]
MODELS = "HBM"
SIDES = ("BUY", "SELL")
YEARS = ("2019", "2020", "2021")


def need(condition, *args):
    if not condition:
        raise ValueError(args)


def table(name, role="", keys=""):
    path = R / "results" / role / "output" if role else R / "shared"
    with (path / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        values = list(csv.DictReader(stream))
    if not keys:
        return values
    by_key = {tuple(r[k] for k in keys.split()): r for r in values}
    need(len(by_key) == len(values), name, "duplicate")
    return by_key


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def match(r, **fields):
    for k, value in fields.items():
        need(str(value) == r[k], r["year"], r.get("model"), r.get("case"), k, r[k], value)


def thresholds(orders, levels, points):
    """Сколько акций на каждой ступени нужно для средней и последней цены"""
    stats = defaultdict(Counter)
    verdict = Counter()
    for r in orders:
        m = r["model"]
        s = 1 if int(r["submitted"]) > 0 else -1
        side = "BUY" if s == 1 else "SELL"
        rec = levels[r["year"], m, r["signal"], r["security_id"]]
        if r["status"] == "UNKNOWN":
            match(rec, status="UNKNOWN", worst_usd="", average_usd="", first_usd="")
            verdict["unknown"] += 1
            for case in points:
                stats[case, m, side]["missing"] += 1
            continue
        n = abs(int(r["filled"]))
        c = int(r["price_cents"])
        h = (c + 9999) // 10000
        margin = (int(r["limit_cents"]) - c) * s
        need(n > 0 and margin >= 0 and c > 0, r)
        first = (n * c + 99) // 100
        avg = None
        for lots in range(1, n + 1):
            d = (lots * c + 99) // 100
            k = d * 100 // c
            last = h * ((n - 1) // k)
            if c + s * last <= 0:
                continue
            if avg is None and h * sum(i // k for i in range(n)) <= n * margin:
                avg = d
            if last <= margin:
                break
        match(rec, status="OK", average_usd=avg, worst_usd=d, first_usd=first)
        verdict["avg"] += avg < d
        for case, (x, y) in points.items():
            a = stats[case, m, side]
            a["recorded"] += 1
            k = 100 * (x if s == 1 else y) // c
            can = min(n, k * (1 + margin // h))
            a["short_shares"] += n - can
            a["full" if can == n else "partial" if can else "blocked"] += 1
            if can == n:
                a["multi"] += k < n
                gross = h * sum(i // k for i in range(n))
                a["full_price_micro"] += 10000 * gross
                a["full_fee_delta_micro"] += s * 3 * gross
    return stats, verdict


def axis(orders, side, u):
    """Проверка всех целых глубин по сумме номера ступени каждой акции"""
    required = 0
    delta = defaultdict(Counter)
    for r in orders:
        if not r["filled"]:
            continue
        q = int(r["filled"])
        if (q > 0) != (side == "BUY"):
            continue
        n, c, limit = abs(q), int(r["price_cents"]), int(r["limit_cents"])
        key = (r["model"], int(r["month"]))
        h = (c + 9999) // 10000
        available = 1 + abs(limit - c) // h
        first = (c * ((n - 1) // available + 1) + 99) // 100
        required = max(required, first)
        old = 0
        for k in range(1, n + 1):
            d = (k * c + 99) // 100
            if d < first:
                continue
            total = h * sum(i // (100 * d // c) for i in range(n)) * (10003 if q > 0 else 9997)
            delta[d][key] += total - old
            old = total
    monthly = Counter()
    costs = {}
    for d in range(u + 1):
        if d in delta:
            monthly.update(delta[d])
        if d >= required:
            costs[d] = {
                m: tuple(accumulate([monthly[m, t] for t in range(1, 13)], initial=0)) for m in MODELS
            }
    need(all(not a[-1] for a in costs[u].values()), "full", side)
    return costs


def joint_bounds(year, rooms, buy, sell, front, neighbors, choice, u):
    def passes(x, y):
        return (
            x in buy
            and y in sell
            and all(buy[x][m][i] + sell[y][m][i] <= room for (m, i), room in rooms.items())
        )

    pairs = []
    floor = {}
    for row in front:
        lo, hi = int(row["x_lo"]), int(row["x_hi"])
        need(lo == len(floor) and lo <= hi, row)
        if row["status"] == "FAIL":
            need(not passes(hi, u), row)
            floor.update(dict.fromkeys(range(lo, hi + 1)))
            continue
        y = int(row["y_min"])
        need(passes(lo, y) and not passes(lo - 1, y) and not passes(hi, y - 1), lo, hi, y)
        match(neighbors[year, str(lo), str(y)], sum_usd=lo + y, left_status="FAIL", down_status="FAIL")
        floor.update(dict.fromkeys(range(lo, hi + 1), y))
        pairs.append((lo, y))
    need(len(floor) == u + 1, year)
    eq = next(d for d in range(u + 1) if passes(d, d))
    total, x, y = min((a + b, a, b) for a, b in pairs)
    match(choice, equal_usd=eq, opt_x=x, opt_y=y, saving_usd=2 * eq - total, pareto_points=len(pairs))
    return eq, pairs, floor


def check_costs(year, axis, side, lower, reference):
    prev = None
    for d, books in axis.items():
        if d < lower:
            continue
        amounts = tuple(books[m][-1] for m in MODELS)
        if amounts != prev:
            match(
                reference.pop((year, side, str(d))),
                **{m.lower() + "_micro": v for m, v in zip(MODELS, amounts)},
            )
            prev = amounts


def gaps(year, cap, buy, sell, floor, data, leads):
    """Все x поштучно. Для допустимых y берем минимумы и максимумы справа"""
    leader = max(cap, key=cap.get)
    least = {}
    for pair in ("B-H", "B-M", "H-M"):
        l, r = pair.split("-")
        base = cap[l] - cap[r]
        left = {x: base - b[l][-1] + b[r][-1] for x, b in buy.items()}
        right = {y: b[r][-1] - b[l][-1] for y, b in sell.items()}
        lo, hi = {}, {}
        for y in reversed(right):
            lo[y] = min(right[y], lo.get(y + 1, right[y]))
            hi[y] = max(right[y], hi.get(y + 1, right[y]))
        for region in ("ALL", "DIAGONAL"):
            row = data[year, pair, region]
            if region == "ALL":
                minimum = min(left[x] + lo[y] for x, y in floor.items() if y is not None)
                maximum = max(left[x] + hi[y] for x, y in floor.items() if y is not None)
            else:
                values = [left[x] + right[x] for x, y in floor.items() if y is not None and x >= y]
                minimum, maximum = min(values), max(values)
            need(base * minimum > 0 and base * maximum > 0, pair, year, region)
            match(
                row, status="PASS", min_micro=minimum, max_micro=maximum, equality="NO", initial_micro=base
            )
            for tag in ("min", "max"):
                x, y = int(row[tag + "_x"]), int(row[tag + "_y"])
                need(floor[x] is not None and y >= floor[x] and (region == "ALL" or x == y), x, y)
                need(left[x] + right[y] == int(row[tag + "_micro"]), row)
            if leader in pair:
                margin = minimum if l == leader else -maximum
                least[region] = min(margin, least.get(region, margin))
    for region, value in least.items():
        match(leads[year, region], leader=leader, min_lead_micro=value)
    return leader, least


def liquidity(year, coords, packets, buy, sell, rooms, missing, release, stress):
    counts = Counter()
    for x, y in coords:
        for (m, i), room in rooms.items():
            r = release.pop((year, str(x), str(y), m, str(i + 1)))
            slack = room - buy[x][m][i] - sell[y][m][i]
            need(slack >= 0, year, x, y, m, i)
            match(
                r, slack_micro=slack, past_buy_extra_micro=buy[x][m][i], past_sell_extra_micro=sell[y][m][i]
            )
            if not i:
                match(r, status="NO_BASE", fraction="")
                continue
            sale = int(packets[m, i - 1]["sell_micro"])
            net = sale * 9997 // 10000 - (sell[y][m][i] - sell[y][m][i - 1])
            count = missing[m, i - 1]
            match(r, previous_unrecorded_sales=count)
            if not net:
                match(r, status="UNKNOWN" if count else "NO_BASE", fraction="")
                continue
            match(r, status="OK", proceeds_micro=net, fraction=min(Fraction(slack, net), 1))
            for tag in ("EQUAL", "FULL"):
                if tag in r["labels"]:
                    counts[tag, "base"] += 1
                    counts[tag, "partial"] += int(bool(count))
                    for f in (1, 10):
                        counts[tag, f] += slack * f < net
    for f in (1, 10):
        row = stress[year, str(Fraction(1, f))]
        match(
            row,
            matched_positive_bases=counts["EQUAL", "base"],
            matched_incomplete_bases=counts["EQUAL", "partial"],
            equal_deficits=counts["EQUAL", f],
            full_deficits=counts["FULL", f],
        )
    return counts


def loss(values):
    return max(Fraction(top - n, top) for n, top in zip(values, accumulate(values, max)))


def projected(year, case, x, y, orders, packets, rooms, days, daily, prefix):
    # Ровно в день исполнения расход покупки и уменьшение чистой выручки разделены
    added = Counter()
    stops = []
    for r in orders:
        if not r["filled"]:
            continue
        m, i = r["model"], int(r["month"]) - 1
        q, c, lim = int(r["filled"]), int(r["price_cents"]), int(r["limit_cents"])
        k = (x if q > 0 else y) * 100 // c
        step = (c + 9999) // 10000
        if not k or ((abs(q) - 1) // k) * step > abs(lim - c):
            stops.append(r["execution"])
            continue
        added[m, i, q > 0] += sum(j // k for j in range(abs(q))) * step * (10003 if q > 0 else 9997)
    for (m, i), r in packets.items():
        prev = sum(added[m, j, side] for j in range(i) for side in (True, False))
        if prev > rooms[m, i]:
            stops.append(r["signal"])
    stop = min(stops, default="")
    lengths = set()
    for m in MODELS:
        nav, base = [], []
        for day in days[m]:
            dt = day["date"]
            if stop and dt >= stop:
                break
            paid = settled = pending = 0
            for i in range(12):
                p = packets[m, i]
                if dt < p["execution"]:
                    break
                paid += added[m, i, True]
                if p["first_zero"] and p["first_zero"] <= dt:
                    settled += added[m, i, False]
                else:
                    pending += added[m, i, False]
            cash = int(day["cash_micro"]) - paid - settled
            sales = int(day["sales_micro"]) - pending
            rights, stocks = int(day["rights_micro"]), int(day["stocks_micro"])
            base.append(int(day["nav_micro"]))
            nav.append(cash + sales + stocks + rights)
            need(base[-1] - nav[-1] == paid + settled + pending, m, dt)
            match(
                daily.pop((year, case, m, dt)),
                nav_micro=nav[-1],
                cash_micro=cash,
                sales_micro=sales,
                stocks_micro=stocks,
                rights_micro=rights,
                base_nav_micro=base[-1],
                buy_extra_micro=paid,
                sell_extra_micro=settled + pending,
                pending_sell_extra_micro=pending,
                settled_sell_extra_micro=settled,
            )
        row = prefix[year, case, m]
        match(row, transitions=len(nav) - 1, first_block=stop, through=days[m][len(nav) - 1]["date"])
        if len(nav) > 1:
            match(
                row,
                status="OK",
                nav_micro=nav[-1],
                base_nav_micro=base[-1],
                dd=loss(nav),
                base_dd=loss(base),
            )
        else:
            match(row, status="UNKNOWN", nav_micro="", base_nav_micro="", dd="", base_dd="")
        lengths.add(len(nav) - 1)
    need(len(lengths) == 1, year, case)
    return lengths.pop()


def run(dest):
    orders = table("orders")
    days = table("days")
    pts = table("points")
    bounds = table("frontier")
    costs = table("costs", keys="year side depth")
    capital = table("years", keys="year model")
    quotes = table("levels", "sol_4", "year model signal security_id")
    depth = table("depth", "sol_4", "year case model side")
    choice = table("choice", "sol_1", "year")
    neighbors = table("front", "sol_1", "year x y")
    distances = table("gaps", "astra", "year pair region")
    leaders = table("leaders", "astra", "year region")
    stress = table("stress_summary", "sol_3", "year alpha")
    release = table("release", "sol_3", "year x y model month")
    daily = table("daily", "sol_2", "year case model date")
    prefix = table("prefix", "sol_2", "year case model")
    counts = tuple(map(len, (quotes, depth, neighbors, distances, release, daily, prefix)))
    need(counts == (1412, 180, 682, 18, 24768, 16107, 90), counts)
    output = []
    for year in YEARS:
        p = {(r["model"], int(r["month"]) - 1): r for r in table("packets") if r["year"] == year}
        stock = [r for r in orders if r["year"] == year]
        dates = {m: [d for d in days if d["year"] == year and d["model"] == m] for m in MODELS}
        rooms = {}
        missing = Counter()
        reserve = Counter()
        for o in stock:
            k = o["model"], int(o["month"]) - 1
            q = int(o["submitted"])
            if q > 0:
                reserve[k] += q * int(o["limit_cents"]) * 10003
            elif not o["filled"]:
                missing[k] += 1
        for k, r in p.items():
            match(r, reserve_micro=reserve[k], prior_status="PASS")
            need(r["sale_status"] in ("CLEARED", "NO_RECORDED_SALE"), k)
            rooms[k] = int(r["cash_micro"]) - reserve[k]
        cap = {m: int(capital[year, m]["nav_micro"]) for m in MODELS}
        points = {r["case"]: (int(r["x"]), int(r["y"])) for r in pts if r["year"] == year}
        u = points["FULL"][0]
        stats, v = thresholds(stock, quotes, points)
        for key, nums in stats.items():
            row = depth[(year,) + key]
            match(
                row,
                **{k: nums[k] for k in "recorded missing multi full partial blocked short_shares".split()},
            )
            if nums["full"]:
                match(
                    row,
                    full_price_micro=nums["full_price_micro"],
                    full_fee_delta_micro=nums["full_fee_delta_micro"],
                )
        b, s = (axis(stock, side, u) for side in SIDES)
        eq, pairs, floor = joint_bounds(
            year, rooms, b, s, [r for r in bounds if r["year"] == year], neighbors, choice[year,], u
        )
        need(points["EQUAL"] == (eq, eq) and points["BELOW"] == (eq - 1, eq - 1), year)
        need(points["LEFT"] == pairs[0] and points["BOTTOM"] == pairs[-1], year)
        check_costs(year, b, "BUY", pairs[0][0], costs)
        check_costs(year, s, "SELL", pairs[-1][1], costs)
        leader, least = gaps(year, cap, b, s, floor, distances, leaders)
        counts = liquidity(
            year, set(pairs) | {points["EQUAL"], points["FULL"]}, p, b, s, rooms, missing, release, stress
        )
        lengths = {
            case: projected(year, case, x, y, stock, p, rooms, dates, daily, prefix)
            for case, (x, y) in points.items()
        }
        for name, (x, y) in points.items():
            need((lengths[name] == lengths["FULL"]) == (floor[x] is not None and y >= floor[x]), year, name)
        output.append(
            dict(
                year=year,
                recorded=len(stock) - v["unknown"],
                unknown=v["unknown"],
                average_false_pass=v["avg"],
                pareto=len(pairs),
                pairs=sum(u + 1 - y for y in floor.values() if y is not None),
                equal_usd=eq,
                full=lengths["EQUAL"],
                below=lengths["BELOW"],
                leader=leader,
                lead_micro=least["ALL"],
                diagonal_lead_micro=least["DIAGONAL"],
                delay_base=counts["EQUAL", "base"],
                partial=counts["EQUAL", "partial"],
                equal_delay_10pct=counts["EQUAL", 10],
                full_delay_10pct=counts["FULL", 10],
            )
        )
    need(not costs and not release and not daily, len(costs), len(release), len(daily))
    dest.mkdir()
    write(dest, "comparison", output)
    print("R99", len(orders), len(neighbors), len(depth), len(distances), len(prefix))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
