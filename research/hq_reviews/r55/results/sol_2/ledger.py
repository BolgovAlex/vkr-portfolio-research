from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction


SCOPE = "PREFIX_R25_R33"
PREPARATION = "PREPARATION_ONLY"
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
RATES = (0, 3, 5, 10, 25, 50)
START, END = "2019-12-31", "2020-02-28"
CALENDAR = {
    "2019-12-31": "2020-01-02",
    "2020-01-31": "2020-02-03",
}
MICRO = 1_000_000
CENT = 10_000
START_NAV = 100_000 * MICRO
BASE_FEE = 3


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Day:
    date: str
    step: int
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int
    grants: int
    payments: int
    released: int


@dataclass(frozen=True)
class Package:
    signal: str
    execution: str
    buy_u: int
    sell_u: int
    limit_u: int


@dataclass(frozen=True)
class Gate:
    model: str
    signal: str
    limit_u: int
    cash_at_0: int
    cash_u: int

    @property
    def threshold(self):
        return Fraction(self.cash_at_0 - CENT * self.limit_u, self.cash_u + self.limit_u)

    def amounts(self, fee):
        before = self.cash_at_0 - fee * self.cash_u
        reserve = (CENT + fee) * self.limit_u
        return before, reserve, before - reserve


def read_days(rows):
    by_book = {m: [] for m in BOOKS}
    for row in rows:
        book = row["model"]
        require(row["scope"] == SCOPE, f"Область дневного уровня {book}")
        by_book[book].append(Day(
            row["date"], int(row["step"]),
            *(int(row[f"{f}_micro"]) for f in ("cash", "pending", "rights", "equity", "nav",
                                              "grants", "payments", "released_sales")),
        ))
    reference = None
    for book, days in by_book.items():
        days.sort(key=lambda d: d.step)
        dates = [d.date for d in days]
        require([d.step for d in days] == list(range(41)) and dates == sorted(set(dates))
                and dates[0] == START and dates[-1] == END, f"Неполный календарь {book}")
        if reference is None:
            reference = dates
        require(dates == reference and set(CALENDAR).union(CALENDAR.values()) <= set(dates),
                f"Разный календарь книг {book}")
        require(days[0] == Day(START, 0, START_NAV, 0, 0, 0, START_NAV, 0, 0, 0),
                f"Начальные средства {book}")
        for day in days:
            require(day.cash + day.pending + day.rights + day.equity == day.nav
                    and min(day.cash, day.pending, day.rights, day.equity,
                            day.grants, day.payments, day.released) >= 0,
                    f"Разложение исходного уровня {(book, day.date)}")
    return by_book


def read_packages(rows):
    seen = set()
    accum = defaultdict(lambda: [0, 0, 0])
    for row in rows:
        book, signal, security = (row["model"], row["signal"], row["security_id"])
        key = book, signal, security
        n, price, limit, commission = [int(row[f]) for f in
                                      ("signed_qty", "price_cents", "limit_cents", "commission_micro")]
        require(key not in seen and book in BOOKS and row["scope"] == SCOPE
                and row["execution"] == CALENDAR.get(signal) and n and min(price, limit) > 0
                and n * (price - limit) <= 0 and commission == abs(n) * price * BASE_FEE,
                f"Граница, лимит или комиссия исполнения {key}")
        seen.add(key)
        total = accum[book, signal]
        total[0] += max(n, 0) * price
        total[1] += max(-n, 0) * price
        total[2] += max(n, 0) * limit
    require(len(seen) == 64 and accum.keys() == {(b, signal) for b in BOOKS for signal in CALENDAR},
            "Ожидаются 64 сделки и два пакета каждой книги")
    return {b: {s: Package(s, CALENDAR[s], *accum[b, s]) for s in CALENDAR} for b in BOOKS}


def read_next_limits(rows):
    next_u = defaultdict(int)
    seen = set()
    for row in rows:
        book, key = row["model"], (row["model"], row["security_id"])
        n, p = int(row["quantity"]), int(row["limit_cents"])
        require(book in BOOKS and key not in seen and min(n, p) > 0
                and row["scope"] == PREPARATION and row["submission"] == "STOP",
                f"Граница третьего резерва {key}")
        seen.add(key)
        next_u[book] += n * p
    require(len(seen) == 27 and next_u.keys() == set(BOOKS), "Нужны 27 резервируемых заявок")
    return next_u


def check_equity(rows, days):
    totals = defaultdict(int)
    keys = set()
    for row in rows:
        book, when = row["model"], row["date"]
        key = book, when, row["security_id"]
        shares, cents = int(row["shares"]), int(row["cents"])
        require(row["scope"] == SCOPE and key not in keys and shares > 0 and cents > 0,
                f"Остаток выпуска {key}")
        keys.add(key)
        totals[book, when] += shares * cents * CENT
    known = {(book, day.date): day.equity for book, sequence in days.items()
             for day in sequence if day.date in ("2020-01-02", "2020-01-31", "2020-02-03", END)}
    require(len(keys) == 120 and totals == known, "Четыре оценки акций не совпали с дневной таблицей")


def trajectory(book, fee, date_rows, packages):
    """Переносит денежный учет при сохраненном наборе исполнений"""
    execution_days = {package.execution: package for package in packages.values()}
    cash, pending, rights = START_NAV, 0, 0
    buy_total = sale_total = outstanding_u = released_total = 0
    available = True
    days, gates, fee_rows = [], [], []
    for day in date_rows:
        prior_cash_u = buy_total + released_total
        prior_pending_u = outstanding_u
        released_u = outstanding_u if day.released else 0
        if day.released:
            require(released_u > 0 and day.released == (CENT - BASE_FEE) * released_u,
                    f"Сумма освобождения сохраненной продажи {(book, day.date)}")
        released_total += released_u
        outstanding_u -= released_u
        release_cash = (CENT - fee) * released_u
        cash += release_cash
        pending -= release_cash
        opening_cash = cash

        fills = execution_days.get(day.date)
        buy_u = fills.buy_u if fills else 0
        sell_u = fills.sell_u if fills else 0
        buy_cost = (CENT + fee) * buy_u
        if available:
            require(opening_cash >= buy_cost, f"Касса исполнения до выплат {(book, fee, day.date)}")
        cash -= buy_cost
        pending += (CENT - fee) * sell_u
        buy_total += buy_u
        sale_total += sell_u
        outstanding_u += sell_u

        rights += day.grants - day.payments
        cash += day.payments
        nav = cash + pending + rights + day.equity
        d_fee = BASE_FEE - fee
        cash_u = buy_total + released_total
        total_u = buy_total + sale_total
        require(rights == day.rights and cash - day.cash == d_fee * cash_u
                and pending - day.pending == d_fee * outstanding_u
                and pending == (CENT - fee) * outstanding_u and nav - day.nav == d_fee * total_u,
                f"Баланс тарифной поправки {(book, fee, day.date)}")
        valuation_status = "FIXED" if available else "PRO_FORMA"
        if day.date in packages:
            reserve = (CENT + fee) * packages[day.date].limit_u
            available = available and cash >= reserve
            gates.append({
                "model": book, "fee_bp": fee, "signal": day.date, "before_micro": cash,
                "reserve_micro": reserve, "free_micro": cash - reserve,
                "status": "FIXED" if available else "PRO_FORMA",
                "funding": "FITS" if cash >= reserve else "SHORTFALL",
                "valuation_status": valuation_status, "scope": SCOPE,
            })

        status = "FIXED" if available else "PRO_FORMA"
        days.append({
            "model": book, "fee_bp": fee, "date": day.date, "cash_micro": cash,
            "pending_micro": pending, "rights_micro": rights, "equity_micro": day.equity,
            "nav_micro": nav, "status": status, "valuation_status": valuation_status,
            "opening_cash_micro": opening_cash, "cumulative_u": total_u,
            "cash_fee_u": cash_u, "nav_at_3_micro": day.nav, "scope": SCOPE,
        })
        if buy_u or sell_u or released_u:
            fee_rows.append({
                "model": book, "fee_bp": fee, "date": day.date,
                "buy_u": buy_u, "sale_u": sell_u, "released_sale_u": released_u,
                "prior_cash_delta_micro": d_fee * prior_cash_u,
                "prior_pending_delta_micro": d_fee * prior_pending_u,
                "buy_fee_cash_effect_micro": d_fee * buy_u,
                "sale_fee_pending_effect_micro": d_fee * sell_u,
                "release_cash_effect_micro": d_fee * released_u,
                "release_pending_effect_micro": -d_fee * released_u,
                "cash_delta_micro": cash - day.cash, "pending_delta_micro": pending - day.pending,
                "nav_delta_micro": nav - day.nav, "status": status, "scope": SCOPE,
            })
    require(outstanding_u == 0, f"Выручка оставлена к расчету {book}")
    return days, gates, fee_rows


def gate_from_day(close, limit_u):
    return Gate(close["model"], close["date"], limit_u,
                close["cash_micro"] + BASE_FEE * close["cash_fee_u"], close["cash_fee_u"])


def threshold_row(model, target, gate, preparation=False):
    fee = gate.threshold
    require(fee >= 0 and gate.amounts(fee)[2] == 0, f"Порог резерва {gate.model} {gate.signal}")
    return {
        "model": model, "target": target, "binding_model": gate.model, "signal": gate.signal,
        "fee_bp": fee, "cash_at_0_micro": gate.cash_at_0, "cash_u": gate.cash_u,
        "limit_u": gate.limit_u, "domain_from_bp": 0, "domain_to_bp": min(fee, RATES[-1]),
        "threshold_free_micro": 0, "upper_inclusive": "YES",
        "scope": PREPARATION if preparation else SCOPE, "submission": "STOP" if preparation else "",
    }


def first_failure(book, reserves, packages):
    first = next((r for r in reserves if r["funding"] == "SHORTFALL"), None)
    if first is None:
        return {
            "model": book, "fee_bp": "", "signal": "", "status": "NO_SHORTFALL_IN_GRID",
            "before_micro": "", "limit_reserve_micro": "", "fill_cost_micro": "",
            "limit_free_micro": "", "fill_free_micro": "", "needed_limit_topup_micro": "",
            "needed_fill_topup_micro": "", "reserve_minus_fill_micro": "", "fill_funding": "",
            "scope": SCOPE,
        }
    package = packages[first["signal"]]
    cost = (CENT + first["fee_bp"]) * package.buy_u
    fill_free = first["before_micro"] - cost
    return {
        "model": book, "fee_bp": first["fee_bp"], "signal": first["signal"], "status": "PRO_FORMA",
        "before_micro": first["before_micro"], "limit_reserve_micro": first["reserve_micro"],
        "fill_cost_micro": cost, "limit_free_micro": first["free_micro"],
        "fill_free_micro": fill_free, "needed_limit_topup_micro": -first["free_micro"],
        "needed_fill_topup_micro": max(-fill_free, 0), "fill_funding": "FITS" if fill_free >= 0 else "SHORTFALL",
        "reserve_minus_fill_micro": first["reserve_micro"] - cost, "scope": SCOPE,
    }


def run_ledger(days, packages, next_limits):
    daily, reserves, next_rows, changes, thresholds, failures = [], [], [], [], [], []
    base_paths, caps, all_third = {}, {}, {}
    for book in BOOKS:
        band = {fee: trajectory(book, fee, days[book], packages[book]) for fee in RATES}
        base, _, _ = band[BASE_FEE]
        base_paths[book] = base
        base_by_date = {row["date"]: row for row in base}
        gates = [gate_from_day(base_by_date[signal], package.limit_u)
                 for signal, package in packages[book].items()]
        third = gate_from_day(base[-1], next_limits[book])
        caps[book] = min(gates, key=lambda g: g.threshold)
        all_third[book] = third
        for g in gates:
            thresholds.append(threshold_row(book, "PACKAGE", g))
        thresholds.append(threshold_row(book, "PREFIX", caps[book]))
        thresholds.append(threshold_row(book, "THIRD_RESERVE", third, preparation=True))

        book_reserves = []
        for fee, (path, reserve_rows, fee_rows) in band.items():
            daily.extend(path)
            reserves.extend(reserve_rows)
            book_reserves.extend(reserve_rows)
            changes.extend(fee_rows)
            for gate, row in zip(gates, reserve_rows, strict=True):
                require(gate.amounts(fee) == (row["before_micro"], row["reserve_micro"], row["free_micro"]),
                        f"Аффинный резерв {(book, fee, row['signal'])}")
            before, reserve, free = third.amounts(fee)
            require(before == path[-1]["cash_micro"], f"Касса третьего резерва {(book, fee)}")
            next_rows.append({
                "model": book, "fee_bp": fee, "signal": END, "before_micro": before,
                "reserve_micro": reserve, "free_micro": free,
                "funding": "FITS" if free >= 0 else "SHORTFALL",
                "prefix_status": path[-1]["status"], "scope": PREPARATION, "submission": "STOP",
            })
        failures.append(first_failure(book, book_reserves, packages[book]))
    thresholds.extend((
        threshold_row("ALL", "PREFIX", min(caps.values(), key=lambda g: g.threshold)),
        threshold_row("ALL", "THIRD_RESERVE", min(all_third.values(), key=lambda g: g.threshold),
                      preparation=True),
    ))
    return ({
        "daily.csv": daily, "fee_bridge.csv": changes, "reserves.csv": reserves,
        "next.csv": next_rows, "thresholds.csv": thresholds, "first_failure.csv": failures,
    }, base_paths, caps)
