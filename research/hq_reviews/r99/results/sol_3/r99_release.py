"""Доля отсрочки чистой выручки только предыдущей партии"""

from collections import defaultdict
from datetime import date
from fractions import Fraction


F = Fraction
MODELS = ("H", "B", "M")
YEARS = ("2019", "2020", "2021")


class InputIssue(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.record = {"status": status, "key": str(key), "reason": reason}
        super().__init__(f"{status} {key} {reason}")


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise InputIssue(key, reason, status)


def iso(value, key):
    try:
        valid = date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        valid = False
    require(valid, key, "INVALID_DATE")
    return value


def side_cost(quantity, price, limit, depth):
    """Расход в микро-USD и цена последней акции в центах"""
    require(quantity != 0 and price > 0 and limit > 0 and depth >= 0, "order", "INVALID_PRICE_OR_SIZE")
    sign = 1 if quantity > 0 else -1
    n = abs(quantity)
    k = 100 * depth // price
    require(k > 0, "order", "NO_WHOLE_SHARE_ON_LEVEL")
    step = (price + 9999) // 10_000
    last = price + sign * ((n - 1) // k) * step
    require(last > 0 and sign * (last - limit) <= 0, "order", "LAST_SHARE_OUTSIDE_LIMIT")
    a, r = divmod(n, k)
    increments = step * (k * a * (a - 1) // 2 + a * r)
    return increments * (10_000 + 3 * sign), last


def _check_domain(rows, year):
    require(bool(rows), year, "NO_FRONTIER", "UNKNOWN")
    require(all(r["x_lo"] is not None and r["x_hi"] is not None and r["u"] is not None for r in rows),
            year, "FRONTIER_BOUND_UNKNOWN", "UNKNOWN")
    u = rows[0]["u"]
    expected = 0
    for r in sorted(rows, key=lambda a: a["x_lo"]):
        lo, hi, y_min = (r[f] for f in ("x_lo", "x_hi", "y_min"))
        status = r["status"]
        require(r["u"] == u and lo == expected <= hi <= u and status in ("PASS", "FAIL", "UNKNOWN"),
                (year, lo, hi), "INVALID_FRONTIER_INTERVAL")
        if status == "PASS" and y_min is not None:
            require(0 <= y_min <= u, (year, lo), "INVALID_FRONTIER_Y_MIN")
        expected = hi + 1
    require(expected == u + 1, year, "INCOMPLETE_FRONTIER")
    return u


def select_pairs(year, rows, points):
    """Только уже одобренные координаты, с объединением меток"""
    u = _check_domain(rows, year)
    pairs = defaultdict(set)
    issues = []
    for r in rows:
        if r["status"] == "PASS" and r["y_min"] is not None:
            pairs[r["x_lo"], r["y_min"]].add("PARETO")
        elif r["status"] != "FAIL":
            issues.append({"status": "UNKNOWN", "key": f"{year}/{r['x_lo']}",
                           "reason": "FRONTIER_Y_MIN_UNCONFIRMED"})

    named = {}
    for case in ("EQUAL", "FULL"):
        p = points.get(case)
        xy = (p["x"], p["y"]) if p else (None, None)
        if None in xy:
            issues.append({"status": "UNKNOWN", "key": f"{year}/{case}", "reason": "NAMED_POINT_MISSING"})
            continue
        x, y = xy
        block = next((r for r in rows if r["x_lo"] <= x <= r["x_hi"]), None)
        if block is not None and (block["status"] == "UNKNOWN"
                                  or (block["status"] == "PASS" and block["y_min"] is None)):
            issues.append({"status": "UNKNOWN", "key": f"{year}/{case}", "reason": "NAMED_POINT_DOMAIN_UNKNOWN"})
            continue
        require(x == y and (case != "FULL" or x == u) and block is not None
                and block["status"] == "PASS" and block["y_min"] <= y <= u,
                f"{year}/{case}", "NAMED_POINT_OUTSIDE_CONFIRMED_DOMAIN")
        named[case] = xy
        pairs[xy].add(case)
    if not pairs:
        issues.append({"status": "UNKNOWN", "key": year, "reason": "NO_CONFIRMED_PAIR"})
    return pairs, named, issues


def validate_year(year, packets, orders, totals):
    """Сверка дат, своих цен исполнений, комиссий и резерва"""
    references = {}
    known_orders = unknown_outcomes = 0
    for model in MODELS:
        book = (year, model)
        meta = totals[model]
        chain = packets[model]
        require(set(chain) == set(range(1, 13)), book, "PACKET_GRID_MISMATCH")
        start, end = (meta[f] for f in ("start", "end"))
        require(start == f"{int(year)-1}-12-31" and end == f"{year}-12-31", book, "YEAR_BOUNDARIES_MISMATCH")
        previous = start
        counted = recorded_count = 0
        for month, p in sorted(chain.items()):
            key = (*book, month)
            signal, execution, last = (iso(p[f], key) for f in ("signal", "execution", "end"))
            require(signal == previous and signal < execution <= last and last[:7] == f"{year}-{month:02d}",
                    key, "PACKET_DATE_MISMATCH")
            previous = last
            source = orders.get((model, month), [])
            counts = {s: sum(r["status"] == s for r in source) for s in ("RECORDED", "UNKNOWN")}
            require(len(source) == sum(counts.values()), key, "UNSUPPORTED_EXECUTION_STATUS")
            if p["submitted"] is not None:
                require(p["submitted"] == len(source), key, "PACKET_SUBMISSION_COUNT_MISMATCH")
            if p["recorded"] is not None:
                require(p["recorded"] == counts["RECORDED"], key, "PACKET_RECORDED_COUNT_MISMATCH")
            known_orders += counts["RECORDED"]
            unknown_outcomes += counts["UNKNOWN"]
            counted += len(source)
            recorded_count += counts["RECORDED"]
            missing = {1: False, -1: False}
            nominal = {1: 0, -1: 0}
            reserve = 0
            reserve_known = True
            for row in source:
                sid = row["security_id"]
                q, c, limit, submitted = (row[k] for k in ("filled", "price_cents", "limit_cents", "submitted"))
                require(row["signal"] == signal and row["execution"] == execution and submitted not in (0, None),
                        (*key, sid), "ORDER_PACKET_MISMATCH")
                require(limit is None or limit > 0, (*key, sid), "INVALID_LIMIT")
                if submitted > 0:
                    if limit is None:
                        reserve_known = False
                    else:
                        reserve += submitted * limit * 10_003
                if row["status"] == "UNKNOWN":
                    require(q is c is None, (*key, sid), "UNRECORDED_EXECUTION_HAS_VALUES")
                    continue
                sign = 1 if submitted > 0 else -1
                if q is None or c is None:
                    missing[sign] = True
                else:
                    require(0 < q * sign <= submitted * sign and c > 0, (*key, sid), "INVALID_RECORDED_EXECUTION")
                    nominal[sign] += abs(q) * c * 10_000
                if c is not None:
                    compare = (execution, sid)
                    require(c == references.setdefault(compare, c), (*key, sid), "PRICE_DIFFERS_BETWEEN_BOOKS")
            for sign, field in ((1, "buy_micro"), (-1, "sell_micro")):
                if not missing[sign] and p[field] is not None:
                    require(p[field] == nominal[sign], key, "PACKET_NOMINAL_MISMATCH")
            if not any(missing.values()) and p["fees_micro"] is not None:
                require(p["fees_micro"] * 10_000 == sum(nominal.values()) * 3, key, "PACKET_FEE_MISMATCH")
            if reserve_known and p["reserve_micro"] is not None:
                require(p["reserve_micro"] == reserve, key, "PACKET_RESERVE_MISMATCH")
        require(previous == end, book, "FINAL_PACKET_BOUNDARY")
        for value, field in ((counted, "submitted"), (recorded_count, "recorded")):
            require(meta[field] is None or meta[field] == value, book, "ANNUAL_ORDER_COUNT_MISMATCH")
    return known_orders, unknown_outcomes


def packet_cost(rows, sign, depth, cache):
    total = 0
    for row in rows:
        if (row["submitted"] > 0) != (sign > 0) or row["status"] == "UNKNOWN":
            continue
        values = tuple(row[k] for k in ("filled", "price_cents", "limit_cents"))
        if None in values:
            return None
        key = (*values, depth)
        if key not in cache:
            try:
                cache[key] = side_cost(*values, depth)[0]
            except InputIssue as error:
                raise InputIssue(row["security_id"], error.record["reason"]) from error
        total += cache[key]
    return total


def payment_proved(packet, signal):
    if packet["sell_micro"] is None:
        return False
    if packet["sell_micro"] == 0:
        return packet["sale_status"] == "NO_RECORDED_SALE" and not packet["first_zero"]
    first = packet["first_zero"]
    return (packet["sale_status"] == "CLEARED" and bool(first) and
            packet["execution"] < iso(first, packet["execution"]) <= packet["end"] and first < signal)


def _net(sale_nominal, cost):
    net = F(sale_nominal * 9997, 10_000) - cost
    require(net > 0, "proceeds", "NONPOSITIVE_ADJUSTED_PROCEEDS")
    return net


def _plus(left, right):
    return left + right if left is not None and right is not None else None


def release_rows(year, xy, labels, model, packets, orders, cache):
    x, y = xy
    buy_total = sell_total = 0
    past = []
    previous_packet, previous_cost = None, None
    unknown_prev_sells = 0
    for month, packet in sorted(packets.items()):
        signal = packet["signal"]
        key = (year, xy, model, month)
        reasons = []
        cash_fields = (packet["cash_micro"], packet["reserve_micro"], buy_total, sell_total)
        slack = None
        if None in cash_fields:
            reasons.append("CASH_RESERVE_OR_PRIOR_COST_UNKNOWN")
        elif packet["prior_status"] != "PASS" or any(not payment_proved(q, signal) for q in past):
            reasons.append("PRIOR_PAYMENT_UNCONFIRMED")
        else:
            c, r, buy, sale = cash_fields
            slack = c - r - buy - sale
            require(slack >= 0, key, "SAFETY_RESERVE_FAILS_IN_PREPARED_PASS")
        base = fraction = None
        if previous_packet is None:
            status = "NO_BASE"
            reasons.append("FIRST_PACKET")
        elif previous_packet["sell_micro"] == 0 and unknown_prev_sells:
            status = "UNKNOWN"
            reasons.append("PREVIOUS_SALE_WITHOUT_EXECUTION_RECORD")
        elif payment_proved(previous_packet, signal) and previous_packet["sell_micro"] == 0:
            status, base = "NO_BASE", 0
            reasons.append("NO_PREVIOUS_RECORDED_SALE")
        elif not payment_proved(previous_packet, signal) or previous_cost is None:
            status = "UNKNOWN"
            reasons.append("PREVIOUS_PAYMENT_OR_COST_UNKNOWN")
        else:
            base = _net(previous_packet["sell_micro"], previous_cost)
            if slack is None:
                status = "UNKNOWN"
            else:
                status, fraction = "OK", min(F(1), F(slack) / base)
        yield {
            "year": year, "x": x, "y": y, "model": model, "month": month,
            "status": status, "slack_micro": slack, "proceeds_micro": base, "fraction": fraction,
            "labels": "|".join(sorted(labels)), "signal": signal, "reason": "|".join(reasons),
            "coverage_incomplete": int(unknown_prev_sells > 0), "previous_unrecorded_sales": unknown_prev_sells,
            "previous_month": previous_packet["month"] if previous_packet else None,
            "previous_first_zero": (previous_packet["first_zero"] or None) if previous_packet else None,
            "cash_micro": packet["cash_micro"], "reserve_micro": packet["reserve_micro"],
            "past_buy_extra_micro": buy_total, "past_sell_extra_micro": sell_total,
            "previous_sell_extra_micro": previous_cost,
        }
        rows = orders.get((model, month), [])
        if packet["fees_micro"] is None:
            buy_cost = sale_cost = None
        else:
            buy_cost = packet_cost(rows, 1, x, cache)
            sale_cost = packet_cost(rows, -1, y, cache)
        buy_total, sell_total = _plus(buy_total, buy_cost), _plus(sell_total, sale_cost)
        previous_packet, previous_cost = packet, sale_cost
        unknown_prev_sells = sum(r["submitted"] < 0 and r["status"] == "UNKNOWN" for r in rows)
        past.append(packet)
