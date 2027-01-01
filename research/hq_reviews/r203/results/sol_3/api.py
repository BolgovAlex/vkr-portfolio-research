"""Дневные денежные проводки архивного решения R203"""

from collections import Counter
from fractions import Fraction

from r203 import feed


FEE = 3
DEN = 10_000


def _need(row, key):
    value = row.get(key)
    if value is None:
        raise ValueError("UNKNOWN неполный денежный вход")
    return value


def _integer(row, key):
    value = _need(row, key)
    feed.require(type(value) is int, "денежные единицы или количество")
    return value


def _flows(c):
    positions, fills = _need(c, "positions"), _need(c, "fills")
    feed.require({name for name, p in positions.items() if p["sent"]} == set(fills), "ответы на подачу")
    buy_debit = sale_net = 0
    for name, fill in fills.items():
        qty, fee = _integer(fill, "q"), _integer(fill, "fee")
        sent = positions[name]["sent"]
        if qty == 0:
            feed.require(fill.get("price") is None and fee == 0, "отказ с проводкой")
            continue
        price = _integer(fill, "price")
        limit = _integer(positions[name], "limit")
        feed.require(
            qty * sent > 0 and abs(qty) <= abs(sent) and price > 0 and limit > 0
            and qty * (price - limit) <= 0 and fee * DEN == abs(qty) * price * FEE,
            "цена, сумма или количество исполнения",
        )
        if qty > 0:
            buy_debit += qty * price + fee
        else:
            sale_net += -qty * price - fee
    return buy_debit, sale_net


def _target_funding(positions, cash_start, sale_net):
    known_gross = 0
    unpriced = {}
    for name, p in positions.items():
        qty = p["target"] - p["held"]
        if qty <= 0:
            continue
        limit = p.get("limit")
        if limit is None:
            unpriced[name] = qty
        else:
            feed.require(type(limit) is int and limit > 0 and p["sent"] > 0, "лимит покупки")
            known_gross += qty * limit
    lower = Fraction(known_gross * (DEN + FEE), DEN)

    def funding(cash):
        gap = cash - lower
        return {
            "cash": cash,
            "status": "FAIL" if gap < 0 else feed.UNKNOWN if unpriced else feed.PASS,
            "shortfall_lo": str(max(0, -gap)),
            "cash_minus_target": None if unpriced else str(gap),
        }

    return {
        "known_cost_lo": str(lower),
        "exact_cost": None if unpriced else str(lower),
        "unpriced": unpriced,
        "at_signal": funding(cash_start),
        "if_sale_net_available_at_signal": funding(cash_start + sale_net),
    }


def _calendar(c, cash_start, buy_debit, sale_net):
    days = _need(c, "days")
    feed.require(bool(days), "дневной учет пуст")
    execution = _need(c, "execution")
    signal, end = _need(c, "signal"), _need(c, "end")
    dates = [_need(day, "date") for day in days]
    feed.require(
        dates == sorted(set(dates)) and signal < dates[0] and dates[-1] == end and execution in dates,
        "календарь проводок",
    )
    execution_index = dates.index(execution)
    first = days[0]
    cash = cash_start
    pending_start = first["pending"] + first["settled_sales_net"] - (sale_net if not execution_index else 0)
    rights_start = first["rights"] + first["paid_net"] - first["earned"]
    feed.require(min(cash_start, pending_start, rights_start) >= 0, "начальные денежные остатки")
    pending, rights = pending_start, rights_start
    rows = []
    for i, day in enumerate(days):
        buys, paid, settled, earned = (
            _integer(day, key) for key in ("buy_debit", "paid_net", "settled_sales_net", "earned")
        )
        sale = sale_net if i == execution_index else 0
        delta_cash = -buys + paid + settled
        pending += sale - settled
        rights += earned - paid
        close_cash = cash + delta_cash
        feed.require(
            min(buys, paid, settled, earned, close_cash, pending, rights) >= 0
            and buys == (buy_debit if i == execution_index else 0)
            and day["cash_change"] == delta_cash and day["cash"] == close_cash
            and day["pending"] == pending and day["rights"] == rights,
            "дневная денежная сверка",
        )
        rows.append({
            "date": dates[i],
            "phase": _need(day, "phase"),
            "cash_open": cash,
            "cash": close_cash,
            "buy_debit": buys,
            "sale_net": sale,
            "paid_net": paid,
            "settled_sales_net": settled,
            "earned": earned,
            "pending": pending,
            "rights": rights,
        })
        cash = close_cash
    return rows, execution_index, pending_start, rights_start


def _sales_timing(rows, execution_index, pending_start, sale_net):
    old_pending = rows[execution_index - 1]["pending"] if execution_index else pending_start
    paid = 0
    earliest = guaranteed = first_amount = None
    for wait, row in enumerate(rows[execution_index:]):
        paid += row["settled_sales_net"]
        lo, hi = max(0, paid - old_pending), min(sale_net, paid)
        if hi > 0 and earliest is None:
            earliest = wait, row["date"]
        if lo > 0 and guaranteed is None:
            guaranteed = wait, row["date"]
            if earliest == guaranteed:
                first_amount = {"lo": lo, "hi": hi}
    exact = guaranteed if earliest is not None and earliest == guaranteed else None
    return {
        "status": feed.PASS if exact else "NO_SALES" if sale_net == 0 else feed.UNKNOWN,
        "first_date": exact[1] if exact else None,
        "wait_sessions": exact[0] if exact else None,
        "first_possible_date": earliest[1] if earliest else None,
        "received_by_date": guaranteed[1] if guaranteed else None,
        "first_amount": first_amount,
        "settled_from_current": {"lo": max(0, paid - old_pending), "hi": min(sale_net, paid)},
    }


def _rights_paid(rows, rights_start):
    earned = paid = old_lo = 0
    for row in rows:
        earned += row["earned"]
        paid += row["paid_net"]
        old_lo = max(old_lo, paid - earned)
    old_hi = min(paid, rights_start)
    return {
        "from_opening_rights": {"lo": old_lo, "hi": old_hi},
        "from_period_accruals": {"lo": paid - old_hi, "hi": paid - old_lo},
    }


def settlement(c):
    """Сверяет кассу, отложенную выручку и права без оценок бумаг"""
    feed.require(type(c) is dict, "формат решения")
    known = dict.fromkeys((
        "cash_start", "buy_debit", "sale_net", "paid_net", "settled_sales_net",
        "cash_end", "pending", "rights",
    ))
    known.update(book=c.get("book"), phase=c.get("phase"))
    try:
        reserve, slack = _integer(c, "reserve"), _integer(c, "slack")
        feed.require(reserve >= 0 and slack >= 0, "резерв или остаток")
        cash_start = reserve + slack
        known["cash_start"] = cash_start
        buy_debit, sale_net = _flows(c)
        known.update(buy_debit=buy_debit, sale_net=sale_net)
        feed.require(buy_debit <= reserve, "оплата превышает исходный резерв")
        target = _target_funding(c["positions"], cash_start, sale_net)
        rows, i, pending_start, rights_start = _calendar(c, cash_start, buy_debit, sale_net)
    except KeyError:
        return dict(known, status=feed.UNKNOWN, reason="не хватает поля денежного учета")
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != feed.UNKNOWN:
            raise
        return dict(known, status=status, reason=reason)

    execution = rows[i]
    cash_before = execution["cash_open"]
    remaining = cash_before - buy_debit
    return dict(
        known,
        status=feed.PASS,
        book=c["book"],
        signal=c["signal"],
        phase=c["phase"],
        execution=execution["date"],
        end=rows[-1]["date"],
        reserve=reserve,
        slack=slack,
        pending_start=pending_start,
        rights_start=rights_start,
        paid_net=sum(row["paid_net"] for row in rows),
        settled_sales_net=sum(row["settled_sales_net"] for row in rows),
        earned=sum(row["earned"] for row in rows),
        cash_end=rows[-1]["cash"],
        pending=rows[-1]["pending"],
        rights=rows[-1]["rights"],
        purchase_cash={
            "at_session_open": cash_before,
            "after_debit_before_session_credits": remaining,
            "coverage_at_open": feed.PASS if remaining >= 0 else feed.UNKNOWN,
            "same_session_paid_net": execution["paid_net"],
            "same_session_settled_sales_net": execution["settled_sales_net"],
            "if_sale_net_available_early": remaining + sale_net,
        },
        sale_settlement=_sales_timing(rows, i, pending_start, sale_net),
        rights_payments=_rights_paid(rows, rights_start),
        target_funding=target,
        days=rows,
    )


def _summary(rows):
    known = [row for row in rows if row["status"] == feed.PASS]
    funding = Counter()
    for row in known:
        statuses = row["target_funding"]
        pair = statuses["at_signal"]["status"], statuses["if_sale_net_available_at_signal"]["status"]
        funding["/".join(pair)] += 1
    return {
        "decisions": len(rows),
        "unknown": len(rows) - len(known),
        "sessions": sum(len(row["days"]) for row in known),
        "buys_covered_at_session_open": sum(
            row["purchase_cash"]["coverage_at_open"] == feed.PASS for row in known
        ),
        "decisions_with_sales": sum(row["sale_net"] > 0 for row in known),
        "exact_wait_sessions": dict(Counter(
            str(row["sale_settlement"]["wait_sessions"])
            for row in known if row["sale_settlement"]["wait_sessions"] is not None
        )),
        "target_funding_changes": dict(funding),
        "opening_rights_payment_ambiguous": sum(
            row["rights_payments"]["from_opening_rights"]["lo"]
            != row["rights_payments"]["from_opening_rights"]["hi"] for row in known
        ),
        "max_premature_cash_increase": max((row["sale_net"] for row in known), default=None),
    }


def _transitions(cases):
    transitions = {}
    for book in feed.BOOKS:
        ordered = [row for key, row in sorted(cases.items()) if key.startswith(book + "/")]
        for left, right in zip(ordered, ordered[1:]):
            if left["status"] != feed.PASS or right["status"] != feed.PASS:
                continue
            feed.require(
                left["end"] == right["signal"] and left["cash_end"] == right["cash_start"]
                and left["pending"] == right["pending_start"]
                and left["rights"] == right["rights_start"],
                "межсигнальный перенос денежных остатков",
            )
            transitions[f"{book}/{right['signal']}"] = {
                "from_signal": left["signal"],
                "cash": left["cash_end"],
                "pending": left["pending"],
                "rights": left["rights"],
            }
    return transitions


def study():
    cases = {c["id"]: settlement(c) for c in feed.cases()}
    records = list(cases.values())
    transitions = _transitions(cases)
    return {
        "cases": cases,
        "summary": {
            "overall": _summary(records),
            "by_book": {
                book: _summary([row for key, row in cases.items() if key.startswith(book + "/")])
                for book in feed.BOOKS
            },
            "by_phase": {
                phase: _summary([row for row in records if row.get("phase") == phase])
                for phase in ("MODEL", "PLAN_CLOSE_3")
            },
            "reconciled_transitions": len(transitions),
        },
        "transitions": transitions,
    }
