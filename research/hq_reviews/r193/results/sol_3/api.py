"""Сверка денежных потоков и конечных остатков по книгам M03 R2"""

from datetime import date
from decimal import Decimal, DecimalException, ROUND_HALF_EVEN, localcontext

from r193 import feed

ZERO = Decimal(0)
CENT = Decimal("0.01")
FLOW = ("buy_usd", "sell_usd", "fee_usd")
END = ("cash", "sales", "rights", "equity", "paid")


def _require(condition, key):
    if not condition:
        raise ValueError(f"STOP {key}")


def _usd(value):
    if value is None:
        return None
    if type(value) is int:
        return Decimal(value)
    _require(isinstance(value, Decimal) and value.is_finite(), "amount")
    return value


def _sum(*values):
    return None if None in values else sum(values, ZERO)


def _delta(left, right):
    return None if left is None or right is None else left - right


def _same_cents(left, right, key):
    if left is not None and right is not None:
        _require(left.quantize(CENT, rounding=ROUND_HALF_EVEN) == right.quantize(CENT, rounding=ROUND_HALF_EVEN), key)


def _day(value):
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError("STOP date") from None
    _require(parsed.isoformat() == value, "date")
    return parsed


def _calendar(nav):
    if nav is None:
        return None, None, None
    days = tuple(nav)
    _require(bool(days), "nav")
    calendar = tuple(map(_day, days))
    _require(all(a < b for a, b in zip(calendar, calendar[1:])), "nav order")
    initial, closing = _usd(nav[days[0]]), _usd(nav[days[-1]])
    _require(initial is None or initial == feed.START, "initial NAV")
    return days, initial, closing


def _schedule(signals, days):
    if signals is None:
        return None
    _require(bool(signals), "signals")
    schedule = tuple((s.get("signal"), s.get("execution")) for s in signals)
    if any(signal is None or execution is None for signal, execution in schedule):
        return None

    positions = {day: i for i, day in enumerate(days)} if days is not None else None
    previous = None
    for signal, execution in schedule:
        _require(_day(signal) < _day(execution), "signal and execution")
        _require(previous is None or previous <= signal, "execution order")
        if positions is not None:
            _require(signal in positions and execution in positions and positions[execution] == positions[signal] + 1,
                     "execution calendar")
        previous = execution
    return schedule


def _empty_flow():
    return dict.fromkeys(FLOW, ZERO)


def _ledger(signals, schedule):
    if schedule is None:
        return None
    issues, dates, totals = {}, {}, _empty_flow()
    for row, (_, execution) in zip(signals, schedule, strict=True):
        fills, orders = row.get("fills"), row.get("orders")
        if fills is None:
            return None
        day = dates[execution] = _empty_flow()
        for issue, fill in fills.items():
            if fill is None:
                return None
            _require(isinstance(issue, str) and bool(issue) and len(fill) == 3, "fill")
            qty, price, fee = fill
            if None in fill:
                return None
            price, fee = _usd(price), _usd(fee)
            _require(type(qty) is int and qty != 0 and price > 0 and fee >= 0, "fill")
            if orders is not None:
                _require(issue in orders, "unmatched fill")
                ordered = orders[issue][0]
                _require(type(ordered) is int and qty * ordered > 0 and abs(qty) <= abs(ordered), "fill quantity")
            principal = abs(qty) * price
            _same_cents(fee, principal * feed.FEE, "fill commission")
            side = "buy_usd" if qty > 0 else "sell_usd"
            for record in (issues.setdefault(issue, _empty_flow()), day, totals):
                record[side] += principal
                record["fee_usd"] += fee
    return {"issues": issues, "dates": dates, "totals": totals}


def _net(totals):
    return totals["sell_usd"] - totals["buy_usd"] - totals["fee_usd"]


def _view(book):
    dates, initial, closing = _calendar(book.get("nav"))
    signals = book.get("signals")
    schedule = _schedule(signals, dates)
    ledger = _ledger(signals, schedule)
    end = book.get("end")
    end = {key: _usd(end.get(key) if end is not None else None) for key in END}
    cash_and_sales = _sum(end["cash"], end["sales"])
    balance = _sum(cash_and_sales, end["rights"], end["equity"])
    from_flows = _sum(initial, _net(ledger["totals"]) if ledger is not None else None, end["paid"])
    _same_cents(balance, closing, "closing NAV by balances")
    _same_cents(from_flows, cash_and_sales, "cash and sales by flows")
    return {"dates": dates, "initial": initial, "closing": closing, "schedule": schedule,
            "ledger": ledger, "end": end}


def _flow_difference(left, right):
    result = {key: left[key] - right[key] for key in FLOW}
    result["trade_usd"] = result["sell_usd"] - result["buy_usd"]
    result["net_usd"] = result["trade_usd"] - result["fee_usd"]
    return result


def _rows(left, right, key):
    return [
        {key: item, **_flow_difference(left.get(item, _empty_flow()), right.get(item, _empty_flow()))}
        for item in sorted(left.keys() | right.keys())
    ]


def _attribution(left, right):
    for key in ("dates", "schedule"):
        _require(left[key] is None or right[key] is None or left[key] == right[key], key)

    amounts = dict.fromkeys((*FLOW, "trade_usd", "net_usd"))
    rows = execution_rows = None
    a, b = left["ledger"], right["ledger"]
    if a is not None and b is not None:
        amounts = _flow_difference(a["totals"], b["totals"])
        rows = _rows(a["issues"], b["issues"], "id")
        execution_rows = _rows(a["dates"], b["dates"], "execution")

    gap = _delta(left["closing"], right["closing"])
    end = {key: _delta(left["end"][key], right["end"][key]) for key in END}
    start = _delta(left["initial"], right["initial"])
    by_flows = _sum(start, amounts["net_usd"], end["paid"], end["rights"], end["equity"])
    by_balances = _sum(end["cash"], end["sales"], end["rights"], end["equity"])
    _same_cents(by_flows, gap, "pair NAV by flows")
    _same_cents(by_balances, gap, "pair NAV by balances")
    _same_cents(by_flows, by_balances, "pair reconciliation")
    return {
        "status": "PASS" if None not in (gap, by_flows, by_balances) else "UNKNOWN",
        **amounts,
        "paid_usd": end["paid"],
        "rights_usd": end["rights"],
        "equity_usd": end["equity"],
        "cash_usd": end["cash"],
        "pending_sales_usd": end["sales"],
        "gap_usd": gap,
        "gap_by_flows_usd": by_flows,
        "gap_by_balances_usd": by_balances,
        "flow_residual_usd": _delta(gap, by_flows),
        "balance_residual_usd": _delta(gap, by_balances),
        "rows": rows,
        "execution_rows": execution_rows,
    }


def _concentration(rows, key):
    if rows is None:
        return None
    values = sorted(
        ({key: row[key], "net_usd": row["net_usd"]} for row in rows if row["net_usd"]),
        key=lambda row: (-abs(row["net_usd"]), row[key]),
    )
    positive = [row for row in values if row["net_usd"] > 0]
    negative = [row for row in values if row["net_usd"] < 0]
    pos_sum = sum((row["net_usd"] for row in positive), ZERO)
    neg_sum = sum((row["net_usd"] for row in negative), ZERO)
    mass = pos_sum - neg_sum
    minimum = 0
    prior = covered = ZERO
    for minimum, row in enumerate(values, 1):
        prior, covered = covered, covered + abs(row["net_usd"])
        if 10 * covered >= 9 * mass:
            break
    return {
        "nonzero_count": len(values),
        "positive_usd": pos_sum,
        "negative_usd": neg_sum,
        "absolute_sum_usd": mass,
        "cancellation_share": (mass - abs(pos_sum + neg_sum)) / mass if mass else None,
        "minimum_for_90pct": minimum,
        "last_included": values[minimum - 1][key] if minimum else None,
        "previous_covered_usd": prior,
        "covered_usd": covered,
        "previous_share": prior / mass if mass else None,
        "covered_share": covered / mass if mass else None,
        "largest_positive": positive[:3],
        "largest_negative": negative[:3],
    }


def _serialize(value):
    if isinstance(value, Decimal):
        return format(value.copy_abs() if value == 0 else value, f".{max(12, -value.as_tuple().exponent)}f")
    if isinstance(value, dict):
        return {key: _serialize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_serialize(item) for item in value]
    return value


def attribution(left, right):
    """Вернуть разность потоков и остатков на общих датах"""
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            return _serialize(_attribution(_view(left), _view(right)))
    except (AttributeError, KeyError, TypeError, IndexError, DecimalException):
        raise ValueError("STOP book") from None


def study():
    """Посчитать денежное разложение H против каждого контроля"""
    books = feed.books()
    _require(set(books) == set(feed.BOOKS), "books")
    periods = feed.intervals(books["H"])
    _require(len(periods) == 24 and periods[0][0] == "2017-04-03" and periods[-1][1] == "2019-04-01", "intervals")
    _require(all(len(book["nav"]) == 503 and feed.intervals(book) == periods for book in books.values()),
             "calendar")

    with localcontext() as ctx:
        ctx.prec = 64
        views = {name: _view(book) for name, book in books.items()}
        result = {}
        for name in feed.CONTROLS:
            pair = _attribution(views["H"], views[name])
            pair["issue_concentration"] = _concentration(pair["rows"], "id")
            pair["execution_concentration"] = _concentration(pair["execution_rows"], "execution")
            result[name] = pair
        return _serialize(result)
