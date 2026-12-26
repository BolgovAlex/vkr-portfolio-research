from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction


SCOPE = "PREFIX_R25_R33"
BOOKS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
RATES = (0, 3, 5, 10, 25, 50)
START, JAN, END = "2019-12-31", "2020-01-31", "2020-02-28"
CALENDAR = {START: "2020-01-02", JAN: "2020-02-03"}
CENT = 10_000
MICRO = 1_000_000
START_NAV = 100_000 * MICRO
DISPLAY_BP = Decimal("0.000000000001")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pair_status(left, right):
    return "FIXED" if left == right == "FIXED" else "PRO_FORMA"


@dataclass(frozen=True)
class Level:
    date: str
    zero: int
    slope: int

    def at(self, fee):
        return self.zero + self.slope * fee


@dataclass(frozen=True)
class Gate:
    book: str
    signal: str
    cash_0: int
    cash_u: int
    limit_u: int

    @property
    def threshold(self):
        return Fraction(self.cash_0 - CENT * self.limit_u, self.cash_u + self.limit_u)

    def amounts(self, fee):
        before = self.cash_0 - self.cash_u * fee
        reserve = (CENT + fee) * self.limit_u
        return before, reserve, before - reserve


MONEY = ("cash_micro", "pending_micro", "rights_micro", "equity_micro", "nav_micro")


def read_daily(rows):
    paths = {(b, rate): {} for b in BOOKS for rate in RATES}
    for row in rows:
        key = row["model"], int(row["fee_bp"])
        when = row["date"]
        require(key in paths and when not in paths[key] and row["scope"] == SCOPE
                and row["status"] in ("FIXED", "PRO_FORMA"), f"Область дневной строки {key} {when}")
        values = {field: int(row[field]) for field in MONEY}
        require(min(values.values()) >= 0 and sum(values[f] for f in MONEY[:-1]) == values["nav_micro"],
                f"Баланс дневной строки {key} {when}")
        paths[key][when] = {**values, "status": row["status"]}
    dates = sorted(paths["H", 0])
    require(len(dates) == 41 and dates[0] == START and dates[-1] == END
            and set(CALENDAR).union(CALENDAR.values()) <= set(dates), "Нужны 41 общая дата и обе оценки сигнала")
    for key, path in paths.items():
        require(path.keys() == set(dates) and path[START]["nav_micro"] == START_NAV
                and path[START]["cash_micro"] == START_NAV and path[END]["pending_micro"] == 0,
                f"Календарь, начало или остаток выручки к расчету {key}")
    return paths, dates


def read_tape(rows):
    limits, cost_u = defaultdict(int), defaultdict(int)
    used = set()
    for row in rows:
        book, signal, security = row["model"], row["signal"], row["security_id"]
        key = book, signal, security
        when = row["execution"]
        n, p, bound, commission = [int(row[k]) for k in
                                   ("signed_qty", "price_cents", "limit_cents", "commission_micro")]
        require(key not in used and row["scope"] == SCOPE and book in BOOKS
                and when == CALENDAR.get(signal) and n and min(p, bound) > 0
                and n * (p - bound) <= 0 and commission == 3 * abs(n) * p, f"Строка исполнения {key}")
        used.add(key)
        limits[book, signal] += max(n, 0) * bound
        cost_u[book, when] += abs(n) * p
    require(len(used) == 64 and len(limits) == 6 and all(limits.values()),
            "Ожидаются 64 сохраненных исполнения двух пакетов")
    return limits, cost_u


def read_terminal(positions, claims, paths):
    stocks, rights = defaultdict(int), defaultdict(int)
    seen, keys_by_issue = set(), {}
    for row in positions:
        book, security = row["model"], row["security_id"]
        key = book, security
        q, price = int(row["shares"]), int(row["cents"])
        require(book in BOOKS and key not in seen and row["scope"] == SCOPE and row["date"] == END
                and q > 0 and price > 0 and price == keys_by_issue.setdefault(security, price),
                f"Остаток выпуска {key}")
        seen.add(key)
        stocks[book] += q * price
    require(len(seen) == 30 and len(keys_by_issue) == 11, "Ожидаются 30 остатков по 11 выпускам")

    seen.clear()
    counts = defaultdict(int)
    for row in claims:
        book, security = row["model"], row["security_id"]
        key = book, row["event_key"]
        value = int(row["open_at_end_micro"])
        require(book in BOOKS and key not in seen and row["scope"] == SCOPE
                and row["event_key"] == f"{row['ex']}/{security}" and value >= 0
                and row["actual_credit"] == row["actual_spendability"] == "UNKNOWN", f"Открытое право {key}")
        seen.add(key)
        rights[book] += value
        counts[book] += 1
    require(counts == dict.fromkeys(BOOKS, 6), "Ожидаются шесть открытых прав в каждой книге")
    for (book, fee), path in paths.items():
        close = path[END]
        require(stocks[book] * CENT == close["equity_micro"] and rights[book] == close["rights_micro"],
                f"Заключительная стоимость акций или прав {(book, fee)}")
    return stocks


def affine_paths(paths, dates, cost_u):
    series = {}
    for book in BOOKS:
        levels = []
        accrued = 0
        for day in dates:
            accrued += cost_u.get((book, day), 0)
            reference = paths[book, 0][day]
            level = Level(day, reference["nav_micro"], -accrued)
            for fee in RATES:
                row = paths[book, fee][day]
                require(row["nav_micro"] == level.at(fee)
                        and row["equity_micro"] == reference["equity_micro"]
                        and row["rights_micro"] == reference["rights_micro"],
                        f"Тарифный мост дневного уровня {(book, fee, day)}")
            levels.append(level)
        series[book] = levels
    return series


def gates_for_books(paths, limits):
    gates = {book: {} for book in BOOKS}
    for (book, signal), limit in limits.items():
        cash_0 = paths[book, 0][signal]["cash_micro"]
        delta = cash_0 - paths[book, 3][signal]["cash_micro"]
        require(delta >= 0 and delta % 3 == 0, f"Нелинейная касса сигнала {(book, signal)}")
        gate = Gate(book, signal, cash_0, delta // 3, limit)
        require(gate.threshold >= 0 and gate.amounts(gate.threshold)[-1] == 0,
                f"Граница резерва {(book, signal)}")
        for fee in RATES:
            require(gate.amounts(fee)[0] == paths[book, fee][signal]["cash_micro"],
                    f"Линейная касса не совпала {(book, signal, fee)}")
        gates[book][signal] = gate
    caps = {book: min(g.threshold for g in by_signal.values()) for book, by_signal in gates.items()}
    for (book, fee), path in paths.items():
        for when, row in path.items():
            status = "FIXED" if all(fee <= g.threshold for s, g in gates[book].items() if s <= when) else "PRO_FORMA"
            require(status == row["status"], f"Статус финансирования {(book, fee, when)}")
    return gates, caps


def funding_tables(gates, caps):
    grid = []
    for book in BOOKS:
        for fee in RATES:
            proceeds = True
            for signal, gate in sorted(gates[book].items()):
                before, reserve, free = gate.amounts(fee)
                proceeds = proceeds and free >= 0
                grid.append({
                    "model": book, "fee_bp": fee, "signal": signal, "before_micro": before,
                    "reserve_micro": reserve, "free_micro": free, "limit_u": gate.limit_u,
                    "cash_0_micro": gate.cash_0, "cash_slope_micro_per_bp": -gate.cash_u,
                    "threshold_fee_bp": gate.threshold, "threshold_included": "YES",
                    "status": "FIXED" if proceeds else "PRO_FORMA", "scope": SCOPE,
                })
    boundaries = [Fraction(0), *sorted({v for v in caps.values() if 0 < v < RATES[-1]}), Fraction(RATES[-1])]
    intervals = []
    for book in BOOKS:
        for i, (low, high) in enumerate(zip(boundaries, boundaries[1:])):
            mid = (low + high) / 2
            intervals.append({
                "model": book, "fee_bp": low, "fee_to_bp": high,
                "lower_included": "NO" if i else "YES", "upper_included": "YES",
                "prefix_threshold_fee_bp": caps[book],
                "status": "FIXED" if mid <= caps[book] else "PRO_FORMA", "scope": SCOPE,
            })
    return grid, intervals


def exit_values(paths, stocks):
    result = []
    examples = []
    for book in BOOKS:
        equity = stocks[book] * CENT
        for fee in RATES:
            close = paths[book, fee][END]
            gross = equity
            cost = fee * stocks[book]
            net = gross - cost
            cash, rights, mark = [close[f"{k}_micro"] for k in ("cash", "rights", "nav")]
            end = cash + rights + net
            require(end == mark - cost, f"Выход заменяет акции, а не добавляет выручку {(book, fee)}")
            result.append({
                "model": book, "fee_bp": fee, "mark_micro": mark, "proceeds_micro": net,
                "cost_micro": cost, "exit_micro": end, "cash_micro": cash, "rights_micro": rights,
                "gross_equity_micro": gross, "valuation": "EXIT_ESTIMATE", "status": close["status"],
                "scope": SCOPE,
            })
            if fee == 10:
                examples.append({
                    "model": book, "fee_bp": fee, "exit_micro": end,
                    "wrong_double_proceeds_micro": mark + net, "wrong_double_fee_micro": end - cost,
                    "valuation": "ACCOUNTING_ERROR_EXAMPLE", "status": close["status"], "scope": SCOPE,
                })
    return result, examples


def log_bp(ratio, multiplier=CENT):
    require(ratio > 0, "Неположительное отношение для логарифма")
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        return (Decimal(ratio.numerator) / ratio.denominator).ln() * multiplier


def display_log(value):
    with localcontext() as ctx:
        ctx.rounding = ROUND_HALF_EVEN
        return value.quantize(DISPLAY_BP)


def compare_growth(paths, exits):
    result = []
    index = {(r["model"], r["fee_bp"]): r for r in exits}
    hurdle = Fraction(201, 200)
    with localcontext() as ctx:
        ctx.prec = 60
        target = log_bp(hurdle) / 12
        for left, right in PAIRS:
            for fee in RATES:
                l, r = index[left, fee], index[right, fee]
                january = Fraction(paths[left, fee][JAN]["nav_micro"], paths[right, fee][JAN]["nav_micro"])
                mark = Fraction(l["mark_micro"], r["mark_micro"])
                end = Fraction(l["exit_micro"], r["exit_micro"])
                left_shift = Fraction(l["exit_micro"], l["mark_micro"])
                right_shift = Fraction(r["mark_micro"], r["exit_micro"])
                require(mark * left_shift * right_shift == end, f"Мост логарифмов {(left, right, fee)}")
                result.append({
                    "pair": f"{left}-{right}", "fee_bp": fee,
                    "mean_mark_bp": display_log(log_bp(mark, 5000)),
                    "mean_exit_bp": display_log(log_bp(end, 5000)),
                    "mean_shift_bp": display_log(log_bp(end / mark, 5000)),
                    "left_mean_shift_bp": display_log(log_bp(left_shift, 5000)),
                    "right_mean_shift_bp": display_log(log_bp(right_shift, 5000)),
                    "jan_mark_bp": display_log(log_bp(january)), "jan_exit_bp": display_log(log_bp(january)),
                    "feb_mark_bp": display_log(log_bp(mark / january)),
                    "feb_exit_bp": display_log(log_bp(end / january)),
                    "descriptive_threshold_bp": display_log(target),
                    "mark_above_threshold": "YES" if mark ** 6 > hurdle else "NO",
                    "exit_above_threshold": "YES" if end ** 6 > hurdle else "NO",
                    "valuation": "EXIT_ESTIMATE", "status": pair_status(l["status"], r["status"]),
                    "scope": SCOPE,
                })
    return result
