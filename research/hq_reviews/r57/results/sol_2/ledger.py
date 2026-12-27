from collections import defaultdict
from dataclasses import dataclass


SCOPE = "PREFIX_R25_R33"
CENTS_TO_MICRO = 10_000
MICRO = 1_000_000
START_NAV = 100_000 * MICRO
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
RATES = (3, 10)
MODES = ("MARK", "EXIT")
PERIODS = ("JAN", "FEB", "WHOLE")
START, JAN, END = "2019-12-31", "2020-01-31", "2020-02-28"
CALENDAR = {START: "2020-01-02", JAN: "2020-02-03"}
CHECKPOINTS = ("2020-01-02", JAN, "2020-02-03", END)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def joint_status(*values):
    return "FIXED" if all(value == "FIXED" for value in values) else "PRO_FORMA"


@dataclass(frozen=True)
class Level:
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int
    status: str

    @property
    def funds(self):
        return self.cash + self.pending


def read_levels(rows):
    paths = {(b, rate): {} for b in BOOKS for rate in RATES}
    for row in rows:
        key, when = (row["model"], int(row["fee_bp"])), row["date"]
        require(key in paths and when not in paths[key] and row["scope"] == SCOPE
                and row["status"] in ("FIXED", "PRO_FORMA"), f"Область дневного уровня {(key, when)}")
        terms = [int(row[f"{f}_micro"]) for f in ("cash", "pending", "rights", "equity", "nav")]
        require(min(terms) >= 0 and sum(terms[:-1]) == terms[-1] and terms[-1] > 0,
                f"Баланс дневного уровня {(key, when)}")
        paths[key][when] = Level(*terms, row["status"])
    dates = sorted(paths["H", 3])
    require(len(dates) == 41 and dates[0] == START and dates[-1] == END
            and set(CHECKPOINTS) <= set(dates), "Нужны 41 общая оценка и четыре контрольных закрытия")
    for key, path in paths.items():
        require(path.keys() == set(dates)
                and path[START] == Level(START_NAV, 0, 0, 0, START_NAV, "FIXED")
                and path[END].pending == 0, f"Начало, конец или даты книги {key}")
    return paths, dates


def read_tape(rows):
    seen = set()
    execution_price = {}
    totals = defaultdict(lambda: [0, 0])
    for row in rows:
        book, signal, when, security = [row[k] for k in ("model", "signal", "execution", "security_id")]
        key = book, when, security
        q, price, limit, commission = [int(row[k]) for k in
                                       ("signed_qty", "price_cents", "limit_cents", "commission_micro")]
        require(book in BOOKS and key not in seen and row["scope"] == SCOPE
                and when == CALENDAR.get(signal) and q and min(price, limit) > 0
                and (price - limit) * q <= 0 and commission == 3 * abs(q) * price,
                f"Направление, дата, лимит или комиссия {key}")
        seen.add(key)
        execution_price[key] = price
        summary = totals[book, when]
        summary[0] += q * price * CENTS_TO_MICRO
        summary[1] += abs(q) * price
    require(len(seen) == 64 and totals.keys() == {(b, d) for b in BOOKS for d in CALENDAR.values()},
            "Ожидаются 64 исполнения в двух пакетах")
    return totals, execution_price


def check_positions(rows, execution_price, paths):
    keys = set()
    mark = {}
    stock_values = defaultdict(int)
    for row in rows:
        book, when, security = [row[k] for k in ("model", "date", "security_id")]
        key = book, when, security
        q, p = int(row["shares"]), int(row["cents"])
        require(book in BOOKS and when in CHECKPOINTS and row["scope"] == SCOPE
                and key not in keys and q > 0 and p > 0, f"Положительный остаток выпуска {key}")
        require(p == mark.setdefault((when, security), p) and p == execution_price.get(key, p),
                f"Расходятся цены на одном закрытии {key}")
        keys.add(key)
        stock_values[book, when] += q * p * CENTS_TO_MICRO
    expected = {(b, day): paths[b, 3][day].equity for b in BOOKS for day in CHECKPOINTS}
    require(len(keys) == 120 and stock_values == expected, "Сверка акций на контрольных закрытиях")


def read_rights(rows, dates):
    grants, payments = defaultdict(int), defaultdict(int)
    seen, event_books = set(), defaultdict(set)
    for row in rows:
        book, security, ex = [row[k] for k in ("model", "security_id", "ex")]
        event = row["event_key"]
        paid_on, state = row["paid_conditional_date"], row["status_at_end"]
        key = book, event
        n, per_share, total, paid, left = [int(row[k]) for k in (
            "quantity_before", "per_share_micro", "grant_micro", "paid_by_end_micro", "open_at_end_micro",
        )]
        require(key not in seen and event == f"{ex}/{security}" and ex in dates[1:]
                and book in BOOKS and row["scope"] == SCOPE
                and row["actual_credit"] == row["actual_spendability"] == "UNKNOWN"
                and min(n, per_share, total, paid, left) >= 0
                and total == n * per_share == paid + left, f"Граница, ключ или сумма права {key}")
        require((state == "PAID_CONDITIONAL" and paid_on in dates and paid_on >= ex and paid == total)
                or (state == "OPEN" and not paid_on and paid == 0), f"Условное погашение права {key}")
        seen.add(key)
        event_books[event].add(book)
        grants[book, ex] += total
        if paid_on:
            payments[book, paid_on] += paid
    require(len(seen) == 36 and all(books == set(BOOKS) for books in event_books.values()),
            "Ожидаются 36 строк прав с единой сеткой событий")
    return grants, payments


@dataclass(frozen=True)
class Components:
    price: int = 0
    income: int = 0
    charge: int = 0

    def __add__(self, other):
        return Components(self.price + other.price, self.income + other.income, self.charge + other.charge)

    @property
    def net(self):
        return self.price + self.income - self.charge


def bridge_days(paths, dates, executions, grants, payments):
    result, totals = [], {}
    for book in BOOKS:
        for fee in RATES:
            path = paths[book, fee]
            parts = {"JAN": Components(), "FEB": Components()}
            fee_u = 0
            for prev, when in zip(dates, dates[1:]):
                before, after = path[prev], path[when]
                signed, nominal_u = executions.get((book, when), (0, 0))
                charge = nominal_u * fee
                signed_u = signed // CENTS_TO_MICRO
                sold_u = (nominal_u - signed_u) // 2
                bought_u = nominal_u - sold_u
                buy_outflow = (CENTS_TO_MICRO + fee) * bought_u
                sale_pending = (CENTS_TO_MICRO - fee) * sold_u
                released = before.pending + sale_pending - after.pending
                fee_u += nominal_u
                paid = after.funds - before.funds + signed + charge
                income = after.rights - before.rights + paid
                price = after.equity - before.equity - signed
                part = Components(price, income, charge)
                require(paid == payments[book, when] and income == grants[book, when]
                        and released >= 0 and after.cash - before.cash == paid + released - buy_outflow
                        and part.net == after.nav - before.nav,
                        f"Баланс цены, прав или средств {(book, fee, when)}")
                reference = paths[book, 3][when]
                require(after.nav - reference.nav == (3 - fee) * fee_u
                        and (after.equity, after.rights) == (reference.equity, reference.rights),
                        f"Подмена цен, прав или тарифа {(book, fee, when)}")
                period = "JAN" if when <= JAN else "FEB"
                parts[period] = parts[period] + part
                result.append({
                    "model": book, "fee_bp": fee, "mode": "MARK", "date": when, "period": period,
                    "price_micro": price, "income_micro": income, "charge_micro": charge,
                    "signed_execution_micro": signed, "conditional_payment_micro": paid,
                    "buy_outflow_micro": buy_outflow, "sale_pending_micro": sale_pending,
                    "released_sales_micro": released,
                    "delta_funds_micro": after.funds - before.funds, "delta_nav_micro": part.net,
                    "status": after.status, "scope": SCOPE,
                })
            totals[book, fee] = parts
    return result, totals


def account_rows(paths, totals):
    accounts = []
    for book in BOOKS:
        for fee in RATES:
            path = paths[book, fee]
            jan, end = path[JAN], path[END]
            require(end.equity % CENTS_TO_MICRO == 0, f"Нецелый номинал остатка {(book, fee)}")
            for mode in MODES:
                extra = fee * (end.equity // CENTS_TO_MICRO) if mode == "EXIT" else 0
                first = totals[book, fee]["JAN"]
                second = totals[book, fee]["FEB"] + Components(charge=extra)
                cases = (
                    ("JAN", START, JAN, START_NAV, jan.nav, first),
                    ("FEB", JAN, END, jan.nav, end.nav - extra, second),
                    ("WHOLE", START, END, START_NAV, end.nav - extra, first + second),
                )
                for period, date_from, date_to, start, close, part in cases:
                    require(start + part.net == close, f"Разложение уровня {(book, fee, mode, period)}")
                    accounts.append({
                        "model": book, "fee_bp": fee, "mode": mode, "period": period,
                        "date_from": date_from, "date_to": date_to, "start_micro": start,
                        "price_micro": part.price, "income_micro": part.income, "charge_micro": part.charge,
                        "exit_charge_micro": extra if period != "JAN" else 0, "net_micro": part.net,
                        "end_micro": close, "status": path[date_to].status, "scope": SCOPE,
                    })
    return accounts
