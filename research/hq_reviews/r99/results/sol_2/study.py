"""Статическая поправка к дневным остаткам сохраненных книг"""

from collections import defaultdict
import csv
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction


YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
CASES = ("D100", "D500", "D1000", "D2500", "D5000", "EQUAL", "BELOW", "FULL", "LEFT", "BOTTOM")
MONTHS = tuple(range(1, 13))
PARTS = ("cash", "sales", "rights", "stocks")
INITIAL = 100_000_000_000


def check(condition, key):
    if not condition:
        raise ValueError(f"{key} - нарушена целостность архива")


def optional(row, name):
    return int(row[name]) if row[name] != "" else None


def load(shared, name, key):
    rows = {}
    with (shared / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            item = key(row)
            check(item not in rows, f"{name}/{item}")
            rows[item] = row
    return rows


@dataclass
class Archive:
    years: dict
    dates: dict
    days: dict
    packets: dict
    orders: dict
    points: dict
    frontier: dict
    conflicts: dict = field(default_factory=dict)


def book(row):
    return row["year"], row["model"]


def read_archive(shared):
    years = load(shared, "years", book)
    days = load(shared, "days", lambda row: (*book(row), row["date"]))
    packets = load(shared, "packets", lambda row: (*book(row), int(row["month"])))
    raw_orders = load(shared, "orders", lambda row: (*book(row), row["signal"], row["security_id"]))
    points = load(shared, "points", lambda row: (row["year"], row["case"]))
    frontier = load(shared, "frontier", lambda row: (row["year"], int(row["x_lo"])))
    dates = {year: sorted(key[2] for key in days if key[:2] == (year, "H")) for year in YEARS}
    orders, known, conflicts = defaultdict(list), {}, defaultdict(list)
    for row in raw_orders.values():
        key = (*book(row), int(row["month"]))
        packet = packets.get(key)
        check(packet is not None and (row["signal"], row["execution"]) == (packet["signal"], packet["execution"]), key)
        check(row["status"] in ("RECORDED", "UNKNOWN") and int(row["submitted"]) != 0, (*key, row["security_id"]))
        submitted, qty, price = int(row["submitted"]), optional(row, "filled"), optional(row, "price_cents")
        limit = optional(row, "limit_cents")
        check(limit is None or limit > 0, (*key, row["security_id"], "limit"))
        if row["status"] == "UNKNOWN":
            check(qty is None and price is None, (*key, row["security_id"]))
        else:
            check((qty is None or (qty * submitted > 0 and abs(qty) <= abs(submitted))) and (price is None or price > 0), (*key, row["security_id"]))
        if row["status"] == "RECORDED" and price is not None:
            compare = (key[0], row["execution"], row["security_id"])
            previous = known.setdefault(compare, (price, key[1]))
            if price != previous[0]:
                conflicts[key[0]].append(dict(model=key[1], check="SOURCE", status="STOP", code="PRICE_CONFLICT",
                                               security_id=row["security_id"], date=row["execution"],
                                               other_model=previous[1], price_cents=price, other_price_cents=previous[0]))
        orders[key].append(row)
    data = Archive(years, dates, days, packets, orders, points, frontier, conflicts)
    validate(data)
    return data


def validate(data):
    books = {(year, model) for year in YEARS for model in MODELS}
    batch_keys = {(*key, month) for key in books for month in MONTHS}
    check(data.years.keys() == books == {key[:2] for key in data.days}, "years/days")
    check(data.packets.keys() == batch_keys == data.orders.keys(), "packets/orders")
    check(data.points.keys() == {(year, case) for year in YEARS for case in CASES}, "points")
    for year in YEARS:
        dates = data.dates[year]
        day_index = {day: i for i, day in enumerate(dates)}
        check(dates and dates[0] == f"{int(year)-1}-12-31" and dates[-1] == f"{year}-12-31", (year, "ends"))
        check(all(date.fromisoformat(day).isoformat() == day and day[:4] == year for day in dates[1:]), (year, "dates"))
        validate_frontier(data, year)
        for model in MODELS:
            key = (year, model)
            total = data.years[key]
            check(dates == sorted(item[2] for item in data.days if item[:2] == key), (*key, "dates"))
            check((total["start"], total["end"], int(total["transitions"])) == (dates[0], dates[-1], len(dates)-1), key)
            initial = optional(data.days[(*key, dates[0])], "nav_micro")
            ending = optional(data.days[(*key, dates[-1])], "nav_micro")
            annual = optional(total, "nav_micro")
            check(initial in (None, INITIAL) and (None in (ending, annual) or ending == annual), (*key, "ends"))
            for day in dates:
                row = data.days[(*key, day)]
                parts = [optional(row, f"{name}_micro") for name in PARTS]
                nav = optional(row, "nav_micro")
                if nav is not None and None not in parts:
                    check(min(parts) >= 0 and sum(parts) == nav > 0, (*key, day, "balance"))
            signal = dates[0]
            submitted = recorded = 0
            for month in MONTHS:
                packet = data.packets[(*key, month)]
                execution, end = packet["execution"], packet["end"]
                check(packet["signal"] == signal and execution in day_index and end in day_index
                      and day_index[signal]+1 == day_index[execution] <= day_index[end], (*key, month, "calendar"))
                ref = data.packets[(year, "H", month)]
                check(all(packet[name] == ref[name] for name in ("signal", "execution", "end")), (*key, month, "calendar"))
                signal = end
                known = [row for row in data.orders[(*key, month)] if row["status"] == "RECORDED"]
                check(len(data.orders[(*key, month)]) == int(packet["submitted"])
                      and len(known) == int(packet["recorded"]), (*key, month, "coverage"))
                if not data.conflicts.get(year):
                    validate_packet(data, key, packet, known)
                submitted += int(packet["submitted"])
                recorded += len(known)
            check(signal == dates[-1] and submitted == int(total["submitted"]) and recorded == int(total["recorded"]), key)


def validate_packet(data, key, packet, known):
    scope = (*key, packet["month"])
    reported_day = optional(packet, "day_cash_micro")
    day_cash = optional(data.days[(*key, packet["signal"])], "cash_micro")
    check(reported_day is None or day_cash is None or reported_day == day_cash, (*scope, "day_cash"))
    check(packet["prior_status"] in ("PASS", "UNKNOWN"), (*scope, "prior_status"))
    checks = [(int(row["submitted"]), optional(row, "limit_cents")) for row in data.orders[(*key, int(packet["month"]))]]
    reserve = optional(packet, "reserve_micro")
    if reserve is not None and all(limit is not None for qty, limit in checks if qty > 0):
        check(reserve == sum(qty * limit * 10_003 for qty, limit in checks if qty > 0), (*scope, "reserve"))
    trades = [(optional(row, "filled"), optional(row, "price_cents")) for row in known]
    if all(qty is not None and price is not None for qty, price in trades):
        for name, value in (
            ("buy_micro", sum(max(0, qty)*price*10_000 for qty, price in trades)),
            ("sell_micro", sum(max(0, -qty)*price*10_000 for qty, price in trades)),
            ("fees_micro", sum(abs(qty)*price*3 for qty, price in trades)),
        ):
            check(optional(packet, name) in (None, value), (*scope, name))


def validate_frontier(data, year):
    rows = sorted((x, row) for (ref, x), row in data.frontier.items() if ref == year)
    stop, upper, diagonal = -1, int(rows[0][1]["u"]), []
    for lo, row in rows:
        hi, low_sell = int(row["x_hi"]), optional(row, "y_min")
        check(lo == stop+1 and lo <= hi <= upper == int(row["u"]), (year, "frontier"))
        stop = hi
        if row["status"] == "PASS":
            check(low_sell is not None and 0 <= low_sell <= upper, (year, "frontier/y"))
            if max(lo, low_sell) <= hi:
                diagonal.append(max(lo, low_sell))
        else:
            check(row["status"] in ("FAIL", "UNKNOWN") and low_sell is None, (year, "frontier/status"))
    check(stop == upper, (year, "frontier/end"))
    if diagonal and all(row["status"] != "UNKNOWN" for _, row in rows):
        equal, below = data.points[(year, "EQUAL")], data.points[(year, "BELOW")]
        least = min(diagonal)
        check((int(equal["x"]), int(equal["y"]), int(below["x"]), int(below["y"]))
              == (least, least, least-1, least-1), (year, "diagonal"))


def ladder(qty, price, limit, depth):
    """Расход в микро-USD и цена последней акции для известного количества"""
    if qty is None or price is None:
        return "UNKNOWN", "MISSING_FILL", None, None
    slots = 100 * depth // price
    if slots == 0:
        return "FAIL", "NO_SHARE", None, None
    count, side = abs(qty), 1 if qty > 0 else -1
    step = (price + 9_999) // 10_000
    blocks, remainder = divmod(count, slots)
    worst = price + side * step * ((count - 1) // slots)
    extra = step * (slots * blocks * (blocks - 1) // 2 + blocks * remainder) * (10_000 + 3 * side)
    if worst <= 0:
        return "FAIL", "NONPOSITIVE_PRICE", None, worst
    if limit is None:
        return "UNKNOWN", "MISSING_LIMIT", None, worst
    if (worst - limit) * side > 0:
        return "FAIL", "LIMIT", None, worst
    return "PASS", None, extra, worst


def execution(rows, model, packet, x, y):
    buy = sell = 0
    issues = []
    for row in rows:
        if row["status"] == "UNKNOWN":
            continue
        qty = optional(row, "filled")
        price, limit = optional(row, "price_cents"), optional(row, "limit_cents")
        side = "BUY" if int(row["submitted"]) > 0 else "SELL"
        depth = x if side == "BUY" else y
        status, code, extra, worst = ladder(qty, price, limit, depth)
        if status != "PASS":
            issues.append(dict(model=model, check="EXECUTION", status=status, code=code,
                               date=packet["execution"], security_id=row["security_id"], side=side,
                               depth_usd=depth, qty=qty, price_cents=price, limit_cents=limit, worst_cents=worst))
        elif side == "BUY":
            buy += extra
        else:
            sell += extra
    return buy, sell, issues


def settlement(data, year, model, packet):
    zero, nominal = packet["first_zero"], optional(packet, "sell_micro")
    if not nominal:
        return None
    if packet["sale_status"] != "CLEARED" or zero not in data.dates[year]:
        return None
    start, end = packet["execution"], packet["end"]
    if not start < zero <= end:
        return None
    net = nominal * 9_997 // 10_000
    checks = ((day, optional(data.days[(year, model, day)], "sales_micro"))
              for day in data.dates[year] if start <= day <= end)
    return zero if all(value == (net if day < zero else 0) for day, value in checks) else None


def drawdown(values):
    top = values[0]
    worst = Fraction(0)
    for value in values:
        top = max(top, value)
        worst = max(worst, Fraction(top - value, top))
    return str(worst)


@dataclass
class Expense:
    buys: int = 0
    sales: int = 0
    settled: int = 0
    pending: list = field(default_factory=list)
    unresolved: bool = False


def cash_test(model, packet, state, day):
    cash, reserve = optional(packet, "cash_micro"), optional(packet, "reserve_micro")
    verified = packet["prior_status"] == "PASS" and not state.unresolved and all(release is not None and release <= day for release, _, _ in state.pending)
    slack = cash - reserve - state.buys - state.sales if verified and cash is not None and reserve is not None else None
    if slack is None or slack < 0:
        return dict(model=model, check="CASH", status="UNKNOWN" if slack is None else "FAIL",
                    code="CASH_UNCONFIRMED" if slack is None else "RESERVE",
                    date=day, cash_micro=cash, reserve_micro=reserve, slack_micro=slack)
    return None


def daily_row(data, year, model, day, state, case):
    base = data.days[(year, model, day)]
    parts = {name: optional(base, f"{name}_micro") for name in ("nav", *PARTS)}
    if None in parts.values():
        return None, "MISSING_BALANCE"
    waiting = state.sales - state.settled
    unplaced = (net for release, _, net in state.pending if release is None)
    if waiting > parts["sales"] or any(parts["sales"] != net for net in unplaced):
        return None, "SALE_ALLOCATION_UNKNOWN"
    cash = parts["cash"] - state.buys - state.settled
    sales = parts["sales"] - waiting
    nav = cash + sales + parts["rights"] + parts["stocks"]
    check(nav == parts["nav"] - state.buys - state.sales and nav > 0, (year, model, day, "adjusted_balance"))
    return dict(year=year, case=case, model=model, date=day,
                **{f"base_{name}_micro": value for name, value in parts.items()},
                nav_micro=nav, cash_micro=cash, sales_micro=sales, rights_micro=parts["rights"],
                stocks_micro=parts["stocks"], buy_extra_micro=state.buys, sell_extra_micro=state.sales,
                settled_sell_extra_micro=state.settled, pending_sell_extra_micro=waiting), None


def analyze(data, year, case):
    point = data.points[(year, case)]
    x, y = int(point["x"]), int(point["y"])
    check(min(x, y) >= 0, (year, case, "depth"))
    dates = data.dates[year]
    series = {model: [] for model in MODELS}
    issues = sorted(data.conflicts.get(year, ()), key=lambda item: item["date"])
    if issues:
        first = issues[0]["date"]
        issues = [item for item in issues if item["date"] == first]
    calendar = defaultdict(list)
    for model in MODELS:
        for month in MONTHS:
            packet = data.packets[(year, model, month)]
            calendar[packet["signal"]].append((model, month, "CASH"))
            calendar[packet["execution"]].append((model, month, "EXECUTION"))
    expenses = {model: Expense() for model in MODELS}
    for day in dates:
        if issues:
            break
        for model, month, op in calendar[day]:
            state, packet = expenses[model], data.packets[(year, model, month)]
            if op == "CASH":
                issue = cash_test(model, packet, state, day)
                if issue:
                    issues.append(issue)
            else:
                buy, sell, obstacles = execution(data.orders[(year, model, month)], model, packet, x, y)
                issues.extend(obstacles)
                if not obstacles:
                    state.buys += buy
                    state.sales += sell
                    release = settlement(data, year, model, packet)
                    has_sales = any(int(row["submitted"]) < 0 and row["status"] == "RECORDED"
                                    for row in data.orders[(year, model, month)])
                    state.unresolved |= has_sales and release is None
                    if sell:
                        nominal = optional(packet, "sell_micro")
                        net = None if nominal is None else nominal * 9_997 // 10_000
                        state.pending.append((release, sell, net))
        if issues:
            break
        rows = {}
        for model in MODELS:
            state = expenses[model]
            state.settled += sum(extra for release, extra, _ in state.pending if release == day)
            state.pending = [(release, extra, net) for release, extra, net in state.pending if release != day]
            row, error = daily_row(data, year, model, day, state, case)
            if error:
                issues.append(dict(model=model, check="ACCOUNT", status="UNKNOWN", code=error, date=day))
            else:
                rows[model] = row
        if issues:
            break
        for model, row in rows.items():
            series[model].append(row)
    accepted = series["H"]
    transitions = max(0, len(accepted) - 1)
    records = {model: summarize(rows) if transitions else None for model, rows in series.items()}
    return dict(year=year, case=case, x=x, y=y, status="OK" if transitions else "UNKNOWN",
                transitions=transitions, total_transitions=len(dates)-1,
                through=accepted[-1]["date"] if accepted else None,
                first_block=issues[0]["date"] if issues else None, reasons=issues,
                records=records, series=series)


def summarize(rows):
    end = rows[-1]
    return dict(base_nav_micro=end["base_nav_micro"], nav_micro=end["nav_micro"],
                base_dd=drawdown([row["base_nav_micro"] for row in rows]),
                dd=drawdown([row["nav_micro"] for row in rows]),
                buy_extra_micro=end["buy_extra_micro"], sell_extra_micro=end["sell_extra_micro"],
                **{f"{name}_micro": end[f"{name}_micro"] for name in PARTS})
