"""Денежное разложение разности счетов по сохраненным оценкам R67"""

from datetime import date
from decimal import Decimal, DecimalException, localcontext

from r188 import feed

BALANCES = ("cash_usd", "pending_usd", "rights_usd", "equity_usd")
LEVELS = ("nav_usd", *BALANCES)
FLOWS = ("price_change_usd", "earned_usd", "paid_net_usd", "fee_usd", "settled_sales_net_usd")


def _require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def _exact(value):
    return type(value) is int or isinstance(value, Decimal) and value.is_finite()


def _validate(rows):
    book = rows[0]["book"]
    _require(isinstance(book, str) and bool(book), "книга")
    previous = None
    for row in rows:
        day = row["date"]
        _require(date.fromisoformat(day).isoformat() == day and row["book"] == book, "календарь")
        _require(all(_exact(row[key]) for key in LEVELS), "остатки")
        _require(sum(row[key] for key in BALANCES) == row["nav_usd"], "сумма остатков")
        if previous is not None:
            _require(day > previous["date"], "порядок дат")
            _require(all(_exact(row[key]) for key in FLOWS), "движения")
            _require(
                row["rights_usd"] - previous["rights_usd"] == row["earned_usd"] - row["paid_net_usd"],
                "движение прав",
            )
            _require(
                row["nav_usd"] - previous["nav_usd"]
                == row["price_change_usd"] + row["earned_usd"] - row["fee_usd"],
                "движение NAV",
            )
        previous = row


def _sign(x):
    return (x > 0) - (x < 0)


def _gaps(left, right, fields):
    return {key: Decimal(left[key]) - Decimal(right[key]) for key in fields}


def _snapshot(level, change, flow):
    return {
        **level,
        "available_change_usd": change["cash_usd"],
        "pending_change_usd": change["pending_usd"],
        "nav_change_usd": change["nav_usd"],
        "settled_sales_net_usd": flow["settled_sales_net_usd"],
    }


def _timing(levels, changes, flows, totals):
    opposite_days = pending_aligned_days = dividend_one_zero_days = 0
    pending_index = dividend_index = None
    largest_pending = largest_dividend_shift = Decimal(0)
    dividend_opposite_days = 0

    for i, (level, change, flow) in enumerate(zip(levels[1:], changes, flows, strict=True)):
        nav_sign = _sign(level["nav_usd"])
        if nav_sign * _sign(level["cash_usd"]) == -1:
            opposite_days += 1
            if nav_sign == _sign(level["cash_usd"] + level["pending_usd"]):
                pending_aligned_days += 1
                size = abs(level["pending_usd"])
                if size > largest_pending:
                    largest_pending, pending_index = size, i

        earned_sign, paid_sign = _sign(flow["earned_usd"]), _sign(flow["paid_net_usd"])
        dividend_one_zero_days += (earned_sign == 0) != (paid_sign == 0)
        if earned_sign * paid_sign == -1:
            dividend_opposite_days += 1
            size = abs(change["rights_usd"])
            if size > largest_dividend_shift:
                largest_dividend_shift, dividend_index = size, i

    pending_example = None
    if pending_index is not None:
        i = pending_index
        credit = next((j for j in range(i + 1, len(flows)) if flows[j]["settled_sales_net_usd"]), None)
        pending_example = {
            "before": levels[i],
            "at": _snapshot(levels[i + 1], changes[i], flows[i]),
            "next_credit": None if credit is None else _snapshot(levels[credit + 1], changes[credit], flows[credit]),
        }

    dividend_example = None
    if dividend_index is not None:
        i = dividend_index
        dividend_example = {
            "date": levels[i + 1]["date"],
            "earned_usd": flows[i]["earned_usd"],
            "paid_usd": flows[i]["paid_net_usd"],
            "rights_change_usd": changes[i]["rights_usd"],
        }
    return {
        "opposite_days": opposite_days,
        "pending_aligned_days": pending_aligned_days,
        "pending_example": pending_example,
        "dividend_timing": {
            "earned_sign": _sign(totals["earned_usd"]),
            "paid_sign": _sign(totals["paid_net_usd"]),
            "opposite_days": dividend_opposite_days,
            "one_zero_days": dividend_one_zero_days,
            "example": dividend_example,
        },
    }


def _bridge(left, right):
    _require(len(left) == len(right) and bool(left), "длины путей")
    _require(left[0]["book"] != right[0]["book"], "одна книга")
    _validate(left)
    _validate(right)
    levels, flows = [], []
    for a, b in zip(left, right, strict=True):
        _require(a["date"] == b["date"] and a["phase"] == b["phase"], "разные календари")
        if levels:
            flows.append(_gaps(a, b, FLOWS))
        levels.append(dict(date=a["date"], phase=a["phase"], **_gaps(a, b, LEVELS)))

    start, end = levels[0], levels[-1]
    changes = [_gaps(after, before, LEVELS) for before, after in zip(levels, levels[1:])]
    span = _gaps(end, start, LEVELS)
    totals = {key: sum((flow[key] for flow in flows), Decimal(0)) for key in FLOWS}
    return {
        "pair": f"{left[0]['book']}-{right[0]['book']}",
        "start": start["date"],
        "end": end["date"],
        "transitions": len(flows),
        "start_nav_gap_usd": start["nav_usd"],
        "end_nav_gap_usd": end["nav_usd"],
        "earned_usd": totals["earned_usd"],
        "paid_usd": totals["paid_net_usd"],
        "rights_change_usd": span["rights_usd"],
        "fee_effect_usd": -totals["fee_usd"],
        "available_change_usd": span["cash_usd"],
        "pending_change_usd": span["pending_usd"],
        "equity_change_usd": span["equity_usd"],
        "nav_change_usd": span["nav_usd"],
        "price_effect_usd": totals["price_change_usd"],
        "settled_sales_net_usd": totals["settled_sales_net_usd"],
        "new_sales_net_usd": span["pending_usd"] + totals["settled_sales_net_usd"],
        **_timing(levels, changes, flows, totals),
    }


def _jsonable(value):
    if isinstance(value, Decimal):
        decimals = max(8, -value.as_tuple().exponent)
        return format(abs(value) if value == 0 else value, f".{decimals}f")
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    return value


def bridge(left, right):
    """Вернуть разность изменений левого и правого счета на общих датах"""
    try:
        with localcontext() as ctx:
            ctx.prec = 50
            return _jsonable(_bridge(left, right))
    except (TypeError, KeyError, DecimalException):
        raise ValueError("STOP несовместимые строки") from None
    except ValueError as exc:
        if str(exc).startswith("STOP "):
            raise
        raise ValueError("STOP формат даты") from None


def study():
    """Применить разложение к каждой паре и к двум фазам исходного пути"""
    paths = feed.paths("R67")
    calendar = paths["H"]
    boundary = next((i for i, row in enumerate(calendar) if row["phase"] == "PLAN_CLOSE_3"), None)
    if boundary is None:
        raise ValueError("UNKNOWN граница PLAN_CLOSE_3")
    _require(
        len(calendar) == 253 and boundary == 113
        and calendar[boundary - 1]["date"] == "2020-06-11"
        and calendar[boundary]["date"] == "2020-06-12"
        and calendar[0]["phase"] == "START"
        and all(row["phase"] == "MODEL" for row in calendar[1:boundary])
        and all(row["phase"] == "PLAN_CLOSE_3" for row in calendar[boundary:]),
        "фазы R67",
    )
    return {
        f"{a}-{b}": {
            "full": bridge(paths[a], paths[b]),
            "MODEL": bridge(paths[a][:boundary], paths[b][:boundary]),
            "PLAN_CLOSE_3": bridge(paths[a][boundary - 1:], paths[b][boundary - 1:]),
        }
        for a, b in feed.PAIRS
    }
