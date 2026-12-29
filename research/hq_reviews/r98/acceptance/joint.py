"""Совместный разбор R98. Сравнение только на сохраненных количествах"""

import csv
import sys
from collections import defaultdict
from fractions import Fraction as Q
from math import ceil, log
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = HERE.parent
YEARS = ("2019", "2020", "2021")
MODELS = "HBM"
RATES = (0, 1, 10, 25, 50, 100, 150, 200)
START = 100_000_000_000


def need(ok, *key):
    if not ok:
        raise ValueError(key)


def rows(name, role=""):
    folder = R / "results" / role / "output" if role else R / "shared"
    with (folder / (name + ".csv")).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def table(name, role, fields, count):
    records = rows(name, role)
    keys = fields.split()
    data = {tuple(r[k] for k in keys): r for r in records}
    need(len(data) == len(records) == count, name, role, "count")
    return data


def save(out, name, records):
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, list(records[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


def book(data, y, m):
    return [r for r in data if r["year"] == y and r["model"] == m]


def expense(weights, b, right=False):
    return sum(w * (1 + c * b // 10000 if right else ceil(c * b / 10000)) for c, w in weights.items())


def slope(weights):
    return Q(sum(w * c for c, w in weights.items()), 10000)


def controls():
    return dict(
        limits=table("limits", "sol_4", "year model signal security_id", 1412),
        cash=table("cash", "sol_1", "year model month", 108),
        buffer=table("buffer", "sol_1", "year model bp", 72),
        signal=table("signals", "sol_3", "year model month bp", 864),
        daily=table("cash_days", "sol_3", "year model date bp", 18240),
        costs=table("costs", "sol_4", "year model bp", 72),
        prefix=table("prefix", "sol_2", "year model bp", 72),
        pair=table("pairs", "astra", "year pair", 9),
        leaders=table("leaders", "astra", "year", 3),
        known=table("controls", "", "year model month bp", 864),
        bounds=table("domain", "", "year model", 9),
    )


def frontier(y, m, orders, packets, a):
    weights = defaultdict(int)
    caps = []
    cash = []
    for p in packets:
        key = (y, m, p["month"])
        row = a["cash"][key]
        need(p["prior_status"] == "PASS" and p["cash_micro"] == p["day_cash_micro"], key, "availability")
        room = int(p["cash_micro"]) - int(p["reserve_micro"])
        limit = Q(row["last_bp"])
        continuous = min(Q(200), room / slope(weights)) if weights else Q(200)
        slack = room - expense(weights, limit)
        need(
            slack == int(row["slack_at_bp_micro"]) >= 0 and Q(row["continuous_bp"]) == continuous,
            key,
            "cash",
        )
        if limit < 200:
            need(
                room - expense(weights, limit, True) == int(row["slack_right_micro"]) < 0, key, "cash right"
            )
        cash.append((limit, continuous, p["signal"], slack, row["slack_right_micro"]))
        omitted = reserve = 0
        for r in orders:
            if r["month"] != p["month"]:
                continue
            q = int(r["submitted"])
            l = int(r["limit_cents"])
            reserve += max(0, q) * l * 10003
            check = a["limits"][y, m, r["signal"], r["security_id"]]
            if r["status"] == "UNKNOWN":
                need(
                    check["status"] == "UNKNOWN" and not check["last_bp"] and not r["filled"],
                    key,
                    "unknown",
                )
                omitted += max(0, q) * l * 10003
                continue
            c = int(r["price_cents"])
            sign = 1 if q > 0 else -1
            cents = sign * (l - c)
            stop = Q(10000 * cents, c)
            need(
                cents >= 0 and stop == Q(check["last_bp"]) and int(check["first_bad_cents"]) == cents + 1,
                key,
                "limit",
            )
            caps.append(stop)
            weights[c] += abs(q) * (10000 + sign * 3)
        need(
            reserve == int(p["reserve_micro"]) and omitted == int(row["omitted_reserve_micro"]),
            key,
            "reserve",
        )
    cash_cap, _, date, slack, right = min(cash)
    price_cap = min(caps)
    bp = min(cash_cap, price_cap)
    need(bp == Q(a["bounds"][y, m]["last_bp"]), y, m, "book boundary")
    return dict(
        year=y,
        model=m,
        last_bp=bp,
        continuous_bp=min(min(i[1] for i in cash), price_cap),
        cash_bp=cash_cap,
        price_bp=price_cap,
        signal=date,
        slack_micro=slack,
        right_micro=right,
    ), weights


def costs(y, m, b, orders, packets, days, a):
    violations = []
    key = (y, m, str(b))
    quotes = defaultdict(int)
    conflict = exact = rounded = extra = 0
    for r in orders:
        if r["status"] != "RECORDED":
            continue
        c, z, l = map(int, (r["price_cents"], r["filled"], r["limit_cents"]))
        n = (c * b + 9999) // 10000
        conflict += int(n > abs(l - c))
        quotes[r["execution"], z > 0] += abs(z) * 10000 * n + 3 * z * n
        rounded += abs(z) * n * 10000
        exact += abs(z) * c * b
        extra += 3 * z * n
    f = a["costs"][key]
    need(
        tuple(
            int(f[k])
            for k in (
                "exact_price_micro",
                "tick_extra_micro",
                "fee_delta_micro",
                "total_extra_micro",
                "conflicts",
            )
        )
        == (exact, rounded - exact, extra, rounded + extra, conflict),
        key,
        "cost",
    )
    clearing = defaultdict(int)
    for p in packets:
        sell = quotes[p["execution"], False]
        if sell:
            need(
                p["sale_status"] == "CLEARED" and p["execution"] < p["first_zero"] < p["end"],
                key,
                "clearing",
            )
            clearing[p["first_zero"]] += sell
    buy = sell = cleared = 0
    path = {}
    for day in days:
        date = day["date"]
        buy += quotes[date, True]
        sell += quotes[date, False]
        cleared += clearing[date]
        r = a["daily"][y, m, date, str(b)]
        need(
            tuple(
                int(r[k])
                for k in (
                    "buy_extra_micro",
                    "cleared_loss_micro",
                    "pending_loss_micro",
                    "cash_loss_micro",
                    "nav_loss_micro",
                )
            )
            == (buy, cleared, sell - cleared, buy + cleared, buy + sell),
            key,
            date,
            "transfer",
        )
        path[date] = (int(day["nav_micro"]) - buy - sell, buy, sell, int(day["rights_micro"]))
    need(buy + sell == rounded + extra and sell == cleared, key, "total")
    minimum = START
    first = ""
    for p in packets:
        k = (y, m, p["month"], str(b))
        control = a["known"][k]
        s = p["signal"]
        _, prior_buy, prior_sell, rights = path[s]
        room = int(p["cash_micro"]) - int(p["reserve_micro"]) - prior_buy - prior_sell
        sig = a["signal"][k]
        need(
            int(sig["slack_micro"]) == int(control["slack_micro"]) == room
            and int(sig["ignore_sales_micro"]) == room + prior_sell
            and int(sig["spend_rights_micro"]) == room + rights,
            k,
            "signal",
        )
        minimum = min(minimum, room)
        if room < 0:
            violations.append((s, m + "/CASH/FAIL"))
            first = first or s
        if control["limit_status"] == "FAIL":
            violations.append((p["execution"], m + "/LIMIT/FAIL"))
        need((control["cash_status"] == "FAIL") == (room < 0), k, "deficit")
    buf = a["buffer"][key]
    need(int(buf["buffer_micro"]) == max(0, -minimum) and first == buf["first_fail_signal"], key, "buffer")
    return path, violations


def horizon(y, b, paths, issues, a):
    stop = min((d for d, _ in issues), default="")
    reasons = sorted(cause for d, cause in issues if d == stop)
    dates = [d for d in paths["H"] if not stop or d < stop]
    for m in MODELS:
        path = paths[m]
        need(dates == [d for d in path if not stop or d < stop], y, m, "calendar")
        row = a["prefix"][y, m, str(b)]
        need(
            row["first_block_date"] == stop
            and int(row["transitions"]) == len(dates) - 1
            and dates[-1] == row["through"]
            and (sorted(row["reason"].split("|")) == reasons if reasons else row["reason"] == "NONE"),
            y,
            m,
            b,
            "horizon",
        )
        if len(dates) < 2:
            need(row["status"] == "UNKNOWN" and not row["nav_micro"], y, b, m)
            continue
        high = 0
        worst = Q(-1)
        for t in dates:
            nav, buy, sell, _ = path[t]
            need(nav > 0, y, m, t)
            if nav > high:
                high, peak = nav, t
            fall = Q(high - nav, high)
            if fall > worst:
                worst, top, bottom = fall, peak, t
        need(
            (
                int(row["nav_micro"]),
                int(row["base_nav_micro"]),
                row["peak"],
                row["trough"],
                Q(row["drawdown"]),
            )
            == (nav, nav + buy + sell, top, bottom, worst)
            and abs(float(row["log_bp"]) - 10000 * log(nav / START)) < 1e-8,
            y,
            m,
            b,
            "return",
        )

    def leader(base):
        if len(dates) < 2:
            return "UNKNOWN"
        values = {m: sum(path[dates[-1]][:3]) if base else path[dates[-1]][0] for m, path in paths.items()}
        return "".join(m for m, v in values.items() if v == max(values.values()))

    return dict(
        year=y,
        bp=b,
        through=dates[-1],
        transitions=len(dates) - 1,
        first_block=stop,
        reason="|".join(reasons),
        base_leader=leader(True),
        adjusted_leader=leader(False),
    )


def ranking(y, base, weights, limits, a):
    common = min(r["last_bp"] for r in limits)
    linear = min(r["continuous_bp"] for r in limits)
    leader = a["leaders"][y,]
    need(Q(leader["last_bp"]) == common and Q(leader["linear_last_bp"]) == linear, y, "scope")
    changes = defaultdict(lambda: defaultdict(int))
    for m in MODELS:
        for c, w in weights[m].items():
            for n in range((200 * c + 9999) // 10000):
                changes[Q(10000 * n, c)][m] += w
    initial = max(base, key=base.get)
    need(initial == leader["initial_leader"], y, "initial")
    # В самой точке b действует прежняя цена, ниже обновляем значения сразу справа
    values = base.copy()
    inside = [(Q(0), values.copy())]
    lost = None
    switches = []
    before = initial
    for b in sorted(changes):
        for m, jump in changes[b].items():
            values[m] -= jump
        if b < common:
            inside.append((b, values.copy()))
        best = max(values.values())
        winner = "".join(m for m in MODELS if values[m] == best)
        if winner != before:
            switches.append((b, winner))
            before = winner
            if lost is None:
                lost = b
    need(
        lost == (Q(leader["first_loss_bp"]) if leader["first_loss_bp"] else None)
        and (lost is None or leader["first_loss_included"] == "0"),
        y,
        "crossing",
    )
    need(
        len(inside) == int(leader["cells_common"])
        and all(values[initial] > max(values[m] for m in MODELS if m != initial) for _, values in inside),
        y,
        "ranking",
    )
    nearest = min(v[initial] - max(v[m] for m in MODELS if m != initial) for _, v in inside)
    need(nearest == int(leader["min_lead_micro"]), y, "lead")
    for x, z in ("BH", "BM", "HM"):
        r = a["pair"][y, x + "-" + z]
        gaps = [v[x] - v[z] for _, v in inside]
        need(Q(r["last_bp"]) == common and gaps[0] == int(r["initial_micro"]), y, x, z)
        for name, value in (("min", min(gaps)), ("max", max(gaps))):
            b = Q(r[name + "_bp"])
            need(
                0 <= b <= common
                and int(r[name + "_micro"])
                == value
                == gaps[0] - expense(weights[x], b) + expense(weights[z], b),
                y,
                x,
                z,
                "witness",
            )
    slopes = {m: slope(v) for m, v in weights.items()}
    roots = [
        Q(base[initial] - base[m], slopes[initial] - slopes[m])
        for m in MODELS
        if slopes[initial] > slopes[m]
    ]
    root = min(roots, default=None)
    need(
        (Q(leader["linear_loss_bp"]) if leader["linear_loss_bp"] else None)
        == (root if root is not None and root <= 200 else None),
        y,
        "linear",
    )
    return dict(
        year=y,
        leader=initial,
        common_bp=common,
        continuous_bp=linear,
        book="".join(r["model"] for r in limits if r["last_bp"] == common),
        cells=len(inside),
        minimum_lead_micro=nearest,
        diagnostic_loss_inf_bp=lost,
        diagnostic_switches="|".join(f"{b}:{m}" for b, m in switches),
        diagnostic_linear_loss_bp=leader["linear_loss_bp"],
    )


def run(out):
    a = controls()
    orders, packets, days = map(rows, ("orders", "packets", "days"))
    grid = []
    boundaries = []
    ranks = []
    for y in YEARS:
        paths = {b: {} for b in RATES}
        problems = defaultdict(list)
        base = {}
        weights = {}
        limits = []
        for m in MODELS:
            fills = book(orders, y, m)
            batches = book(packets, y, m)
            ledger = book(days, y, m)
            base[m] = int(ledger[-1]["nav_micro"])
            edge, weights[m] = frontier(y, m, fills, batches, a)
            limits.append(edge)
            for b in RATES:
                paths[b][m], events = costs(y, m, b, fills, batches, ledger, a)
                problems[b].extend(events)
        boundaries.extend(limits)
        ranks.append(ranking(y, base, weights, limits, a))
        for b in RATES:
            grid.append(horizon(y, b, paths[b], problems[b], a))
    out.mkdir()
    save(out, "books", boundaries)
    save(out, "years", ranks)
    save(out, "periods", grid)
    print("R98", len(a["limits"]), len(a["cash"]), len(a["daily"]), len(a["prefix"]), len(a["pair"]))


if __name__ == "__main__":
    run(Path(sys.argv[1]))
