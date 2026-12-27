"""Денежные ограничения для сохраненных исполнений с исходными сроками"""

import csv
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction


MODELS = ("B", "H", "M")
START_DATE = "2019-12-31"
END_DATE = "2020-04-30"
SIGNALS = (START_DATE, "2020-01-31", "2020-02-28", "2020-03-31")
START_MICRO = 100_000 * 1_000_000
MICRO_PER_CENT = 10_000
FEE_BP = 3
BUY = MICRO_PER_CENT + FEE_BP
SELL = MICRO_PER_CENT - FEE_BP


class InputIssue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(f"{key}/{reason}")
        self.status = status
        self.key = key
        self.reason = reason


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise InputIssue(status, key, reason)


def read_table(path, fields, key_fields):
    table = {}
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            columns = reader.fieldnames or []
            require(len(columns) == len(set(columns)), path.name, "DUPLICATE_COLUMN")
            for field in sorted(set(fields) | set(key_fields)):
                require(field in columns, f"{path.name}/{field}", "MISSING_COLUMN", "UNKNOWN")
            for row in reader:
                label = f"{path.name}/row_{reader.line_num}"
                require(None not in row, label, "EXTRA_COLUMNS")
                key = tuple(row[field] for field in key_fields)
                require(all(key), label, "MISSING_KEY_FIELD", "UNKNOWN")
                label = "/".join((path.name, *key))
                require(key not in table, label, "DUPLICATE_KEY")
                table[key] = row
    except OSError as error:
        raise InputIssue("UNKNOWN", path.name, "SOURCE_UNAVAILABLE") from error
    except (UnicodeError, csv.Error) as error:
        raise InputIssue("STOP", path.name, "MALFORMED_CSV") from error
    return table


def field_integer(row, name, key, minimum=None):
    raw = row[name]
    if raw in (None, "", "UNKNOWN"):
        raise InputIssue("UNKNOWN", f"{key}/{name}", "VALUE_UNAVAILABLE")
    try:
        value = int(raw)
    except ValueError as error:
        raise InputIssue("STOP", f"{key}/{name}", "INVALID_INTEGER") from error
    if minimum is not None:
        require(value >= minimum, f"{key}/{name}", "OUT_OF_RANGE")
    return value


def calendar_date(value, key):
    if value in (None, "", "UNKNOWN"):
        raise InputIssue("UNKNOWN", key, "DATE_UNAVAILABLE")
    try:
        decoded = date.fromisoformat(value)
    except ValueError as error:
        raise InputIssue("STOP", key, "INVALID_DATE") from error
    require(decoded.isoformat() == value, key, "INVALID_DATE")
    return value


def daily_state(rows):
    cash = {}
    nav = {}
    for (model, day), row in rows.items():
        key = f"daily.csv/{model}/{day}"
        require(model in MODELS, key, "UNKNOWN_MODEL")
        calendar_date(day, key)
        require(START_DATE <= day <= END_DATE, key, "OUTSIDE_CONFIRMED_PERIOD")
        cash[model, day] = field_integer(row, "cash", key, 0)
        nav[model, day] = field_integer(row, "nav", key, 0)
        validation = cash[model, day] + sum(field_integer(row, f, key, 0) for f in ("rights", "pending", "equity"))
        require(nav[model, day] == validation, key, "NAV_COMPONENT_MISMATCH")
    dates = sorted({day for _, day in cash})
    for day in sorted(set((*SIGNALS, END_DATE)) | set(dates)):
        for model in MODELS:
            require((model, day) in cash, f"daily.csv/{model}/{day}", "MISSING_ACCOUNT_DAY", "UNKNOWN")
    require(len(dates) == 84, "daily.csv/dates", "INCOMPLETE_PERIOD", "UNKNOWN")
    for model in MODELS:
        require(cash[model, START_DATE] == nav[model, START_DATE] == START_MICRO,
                f"daily.csv/{model}/{START_DATE}", "INITIAL_ACCOUNT_MISMATCH")
    return cash, nav, dates


def package_index(before, cash, nav):
    packages = {}
    submission = {}
    reserve = Counter()
    submitted = Counter()
    for (model, signal, issue), row in before.items():
        key = f"before.csv/{model}/{signal}/{issue}"
        require(model in MODELS and signal in SIGNALS, key, "INVALID_PACKAGE_KEY")
        row_nav = field_integer(row, "nav_micro", key, 0)
        row_cash = field_integer(row, "cash_micro", key, 0)
        row_reserve = field_integer(row, "reserve_micro", key, 0)
        require(row_cash == cash[model, signal] and row_nav == nav[model, signal], key, "SIGNAL_ACCOUNT_MISMATCH")
        package = model, signal
        require(packages.setdefault(package, row_reserve) == row_reserve, key, "INCONSISTENT_RESERVE")
        quantity = field_integer(row, "order", key)
        if quantity:
            limit = field_integer(row, "limit_cents", key, 1)
            submission[model, signal, issue] = quantity, limit
            submitted[package] += 1
            if quantity > 0:
                reserve[package] += quantity * limit * BUY
        else:
            require(row["limit_cents"] in ("", None), key, "LIMIT_WITHOUT_ORDER")
    for model in MODELS:
        for signal in SIGNALS:
            key = f"before.csv/{model}/{signal}"
            package = model, signal
            require(package in packages, key, "MISSING_PACKAGE", "UNKNOWN")
            require(reserve[package] == packages[package], key, "RESERVE_SUM_MISMATCH")
    return submission, reserve, submitted


def settlement_release(row, day, dates):
    key = f"settlements.csv/{day}"
    if row is None:
        raise InputIssue("UNKNOWN", key, "MISSING_SETTLEMENT_ROW")
    settled = calendar_date(row["settlement_t_plus_2"], f"{key}/settlement_t_plus_2")
    release = calendar_date(row["first_open_strictly_after"], f"{key}/first_open_strictly_after")
    require(day < settled < release, key, "INVALID_SETTLEMENT_ORDER")
    index = dates.index(day)
    if index + 2 < len(dates):
        require(settled == dates[index + 2], key, "T_PLUS_TWO_MISMATCH")
    if index + 3 < len(dates):
        require(release == dates[index + 3], key, "RELEASE_SESSION_MISMATCH")
    return release


def executions(orders, submission, closing, settlement, dates):
    groups = {}
    exposures = defaultdict(list)
    turnover = Counter()
    turnover_by_side = Counter()
    refused = 0
    next_day = {signal: dates[dates.index(signal) + 1] for signal in SIGNALS}
    for model, signal, issue in sorted(submission.keys() | orders.keys()):
        key = f"orders.csv/{model}/{signal}/{issue}"
        order_key = model, signal, issue
        require(order_key in submission, key, "ORDER_WITHOUT_SAVED_SUBMISSION")
        require(order_key in orders, key, "SAVED_SUBMISSION_MISSING", "UNKNOWN")
        row = orders[order_key]
        quantity, limit = submission[order_key]
        actual_quantity = field_integer(row, "order", key)
        actual_limit = field_integer(row, "limit_cents", key, 1)
        require((actual_quantity, actual_limit) == (quantity, limit), key, "SUBMISSION_MISMATCH")
        day = calendar_date(row["date"], f"{key}/date")
        require(day == next_day[signal], key, "EXECUTION_SESSION_MISMATCH")
        price = field_integer(row, "close_cents", key, 1)
        close_key = signal, issue, "execution"
        label = f"after.csv/{signal}/{issue}/execution"
        require(close_key in closing, label, "MISSING_EXECUTION_CLOSE", "UNKNOWN")
        close_row = closing[close_key]
        close_day = calendar_date(close_row["date"], f"{label}/date")
        require(close_day == day and field_integer(close_row, "close_cents", label, 1) == price,
                label, "CLOSE_MISMATCH")
        fill = field_integer(row, "fill", key)
        fee = field_integer(row, "fee_micro", key, 0)
        margin = limit - price if quantity > 0 else price - limit
        require(fill == (quantity if margin >= 0 else 0), key, "LIMIT_FILL_MISMATCH")
        require(fee == abs(fill) * price * FEE_BP, key, "FEE_MISMATCH")
        if not fill:
            refused += 1
            continue
        buying = fill > 0
        side = "buy" if buying else "sell"
        group_key = f"{day}/{issue}/{side}"
        amount = abs(fill) * price * (BUY if buying else SELL)
        available = day if buying else settlement_release(settlement.get((day,)), day, dates)
        exposures[model].append((available, group_key, side, amount))
        turnover[model] += abs(fill) * price * MICRO_PER_CENT
        turnover_by_side[model, side] += abs(fill) * price * MICRO_PER_CENT
        limit_bps = Fraction(margin * MICRO_PER_CENT, price)
        group = groups.setdefault(group_key, {"limit_bps": limit_bps, "cost_by_model": {},
                                              "close_cents": price, "orders": []})
        require(group["close_cents"] == price, key, "CONFLICTING_COMMON_CLOSE")
        require(model not in group["cost_by_model"], key, "DUPLICATE_MODEL_GROUP_ORDER")
        group["limit_bps"] = min(group["limit_bps"], limit_bps)
        group["cost_by_model"][model] = Fraction(amount, MICRO_PER_CENT)
        group["orders"].append({
            "model": model, "signal": signal, "date": day, "security_id": issue,
            "order": quantity, "fill": fill, "limit_cents": limit, "close_cents": price,
            "fee_micro": fee, "sale_release": None if buying else available,
        })
    for group in groups.values():
        for model in MODELS:
            group["cost_by_model"].setdefault(model, Fraction(0))
    return groups, exposures, turnover, turnover_by_side, refused


def dividend_payments(rows, dates):
    dates = set(dates)
    payments = Counter()
    for (model, day, issue, origin, action), row in rows.items():
        if action != "PAY_AFTER_TRADE":
            continue
        key = f"events.csv/{model}/{day}/{issue}/{origin}/{action}"
        require(model in MODELS and day in dates, key, "INVALID_PAYMENT_KEY")
        payments[model, day] += field_integer(row, "amount_micro", key, 0)
    return payments


def price_losses(exposures, day):
    return {key: Fraction(amount, MICRO_PER_CENT) for available, key, _, amount in exposures
            if available <= day}


def dated_amounts(exposures, day, side):
    return sum(amount for available, _, direction, amount in exposures if available == day and direction == side)


def verify_daily_cash(cash, dates, exposures, payments):
    for model in MODELS:
        change_since_previous = Counter()
        for day, _, side, amount in exposures[model]:
            change_since_previous[day] += amount if side == "sell" else -amount
        cumulative = START_MICRO
        for day in dates:
            cumulative += change_since_previous[day] + payments[model, day]
            require(cumulative == cash[model, day], f"daily.csv/{model}/{day}", "CASH_IDENTITY_MISMATCH")


def cash_checks(packages, cash, dates, exposures, payments, reserve, submitted):
    checks = []
    expected = {(model, signal) for model in MODELS for signal in SIGNALS}
    for model, signal in sorted(expected | packages.keys()):
        key = f"packages.csv/{model}/{signal}"
        package = model, signal
        require(package in expected, key, "UNEXPECTED_CASH_PACKAGE")
        require(package in packages, key, "MISSING_CASH_PACKAGE", "UNKNOWN")
        row = packages[package]
        execution = dates[dates.index(signal) + 1]
        day = calendar_date(row["execution"], f"{key}/execution")
        require(day == execution, key, "EXECUTION_SESSION_MISMATCH")
        book = exposures[model]
        released = dated_amounts(book, execution, "sell")
        debited = dated_amounts(book, execution, "buy")
        free_at_signal = cash[model, signal]
        reserve_slack = free_at_signal - reserve[package]
        debit_slack = free_at_signal + released - debited
        payout = payments[model, execution]
        require(debit_slack + payout == cash[model, execution], key, "CASH_TIMING_MISMATCH")
        expected_values = {
            "cash_micro": free_at_signal, "reserve_micro": reserve[package], "submitted": submitted[package],
            "reserve_slack_micro": reserve_slack, "sale_release_open_micro": released,
            "cash_before_buy_micro": free_at_signal + released, "buy_debit_micro": debited,
            "execution_slack_micro": debit_slack, "div_pay_after_trade_micro": payout,
            "cash_at_close_micro": cash[model, execution],
        }
        for field, value in expected_values.items():
            require(field_integer(row, field, key, 0) == value, f"{key}/{field}", "CASH_PACKAGE_MISMATCH")
        for day, phase, slack in ((signal, "submit", reserve_slack), (execution, "debit", debit_slack)):
            checks.append({"id": f"{model}/{day}/{phase}", "model": model, "signal": signal,
                           "date": day, "phase": phase, "slack_micro": slack,
                           "rates": price_losses(book, day)})
    return sorted(checks, key=lambda row: (row["date"], row["phase"], row["model"]))


def read_problem(folder, fixed, packages, settlements):
    """Проверяет источники и строит точные коэффициенты потерь на один б.п."""
    try:
        before = read_table(folder / "before.csv", ("nav_micro", "cash_micro", "reserve_micro", "order", "limit_cents"),
                            ("model", "signal", "security_id"))
        closing = read_table(folder / "after.csv", ("date", "close_cents"), ("signal", "security_id", "point"))
        orders = read_table(fixed / "orders.csv", ("date", "order", "limit_cents", "close_cents", "fill", "fee_micro"),
                            ("model", "signal", "security_id"))
        daily = read_table(fixed / "daily.csv", ("cash", "rights", "pending", "equity", "nav"), ("model", "date"))
        events = read_table(fixed / "events.csv", ("amount_micro",), ("model", "date", "security_id", "origin", "action"))
        package_rows = read_table(packages, (
            "execution", "cash_micro", "reserve_micro", "submitted", "reserve_slack_micro", "sale_release_open_micro",
            "cash_before_buy_micro", "buy_debit_micro", "execution_slack_micro", "div_pay_after_trade_micro",
            "cash_at_close_micro",
        ), ("model", "signal"))
        settlement_rows = read_table(settlements, ("settlement_t_plus_2", "first_open_strictly_after"), ("sale_date",))
        cash, nav, dates = daily_state(daily)
        submission, reserve, submitted = package_index(before, cash, nav)
        groups, exposures, turnover, by_side, refused = executions(orders, submission, closing, settlement_rows, dates)
        payments = dividend_payments(events, dates)
        verify_daily_cash(cash, dates, exposures, payments)
        checks = cash_checks(package_rows, cash, dates, exposures, payments, reserve, submitted)
    except InputIssue as error:
        return {"status": error.status, "issues": [{"key": error.key, "reason": error.reason}],
                "groups": {}, "checks": [], "nav": {}, "summary": {}}

    uniform_cash_upper = min(
        (Fraction(check["slack_micro"], sum(check["rates"].values())) for check in checks if check["rates"]),
        default=None,
    )
    uniform_limit_upper = min((group["limit_bps"] for group in groups.values()), default=None)
    summary = {
        "signal_rows": len(before), "submissions": len(orders), "filled_orders": sum(len(x["orders"]) for x in groups.values()),
        "refused_orders": refused, "execution_groups": len(groups), "cash_checks": len(checks), "daily_cash_checks": len(cash),
        "turnover_micro": dict.fromkeys(MODELS, 0) | dict(turnover),
        "buy_turnover_micro": {model: by_side[model, "buy"] for model in MODELS},
        "sell_turnover_micro": {model: by_side[model, "sell"] for model in MODELS},
        "uniform_cash_upper_bp": uniform_cash_upper, "uniform_limit_upper_bp": uniform_limit_upper,
        "uniform_upper_bp": min((x for x in (uniform_cash_upper, uniform_limit_upper) if x is not None), default=None),
    }
    return {"status": "OK", "issues": [], "groups": groups, "checks": checks,
            "nav": {model: nav[model, END_DATE] for model in MODELS}, "summary": summary}
