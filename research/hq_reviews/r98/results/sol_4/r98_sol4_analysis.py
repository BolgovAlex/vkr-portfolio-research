"""Ценовые и денежные ограничения на фиксированных записях"""

from fractions import Fraction

from r98_sol4_inputs import Book, Execution, Issue, Order, check, whole
from r98_sol4_math import BANDS, BP, CONTROL_BP, Costs, aggregate, cost, fields


def limit_row(key: tuple[str, str], order: Order) -> dict:
    e = order.execution
    return {
        "year": key[0], "model": key[1], "signal": order.signal, "security_id": order.security,
        "status": "OK" if e else "UNKNOWN", "last_bp": str(e.guard.last_bp) if e else "",
        "first_bad_cents": e.guard.first_bad_cents if e else "", "execution": order.date, "side": order.side,
        "submitted": order.submitted, "filled": e.quantity if e else None, "price_cents": e.close if e else None,
        "limit_cents": order.limit, "allowance_cents": e.guard.allowance_cents if e else None,
        "touch_at_zero": int(e.guard.allowance_cents == 0) if e else None,
        "reason": "" if e else "NO_OWN_EXECUTION_RECORD",
    }


def _filled(orders: list[Order]) -> list[tuple[Order, Execution]]:
    return [(o, o.execution) for o in orders if o.execution is not None]


def price_boundary(key: tuple[str, str], book: Book) -> tuple[dict, list[dict]]:
    candidates = _filled(book.orders)
    bound = min((e.guard.last_bp for _, e in candidates if e.guard.last_bp is not None), default=None)
    witnesses = []
    compared = book.joint_last
    if bound is not None and compared is not None:
        check(compared <= min(bound, CONTROL_BP[-1]), "KNOWN_JOINT_BOUND_EXCEEDS_PRICE_BOUND")
    if bound is not None:
        witnesses = [limit_row(key, o) for o, e in candidates if e.guard.last_bp == bound]
    scope = min(bound, CONTROL_BP[-1]) if bound is not None else None
    gap = bound - compared if bound is not None and compared is not None else None
    grid_gap = scope - compared if scope is not None and compared is not None else None
    return ({
        "year": key[0], "model": key[1], "status": "OK" if bound is not None else "UNKNOWN",
        "reason": "" if bound is not None else "NO_RECORDED_EXECUTIONS", "price_last_bp": str(bound) if bound is not None else "",
        "price_last_in_range_bp": str(scope) if scope is not None else "", "joint_status": book.joint_status,
        "joint_reason": "MISSING_OR_UNCONFIRMED_JOINT_BOUND" if book.joint_status == "UNKNOWN" else "",
        "joint_last_bp": str(compared) if compared is not None else "", "price_minus_joint_bp": str(gap) if gap is not None else "",
        "price_in_range_minus_joint_bp": str(grid_gap) if grid_gap is not None else "",
        "price_constraint": ("BOUND" if bound < CONTROL_BP[-1] else "FULL") if bound is not None else "UNKNOWN",
        "first_cap_execution_date": min((r["execution"] for r in witnesses), default=""),
        "witnesses": len(witnesses), "recorded": len(candidates), "missing": len(book.orders) - len(candidates),
        "cash_snapshot_differences": sum(p.cash != p.day_cash for p in book.packets),
    }, witnesses)


def _cost_check(control: dict, buys: Costs, sells: Costs, prior: int, bad: int, packet) -> tuple[str, str]:
    check(tuple(whole(control, name) for name in ("buy_extra_micro", "sell_extra_micro", "prior_micro", "limit_conflicts"))
          == (buys.total, sells.total, prior, bad), "CONTROL_COST_OR_CONFLICT_MISMATCH")
    price, cash = control.get("limit_status"), control.get("cash_status")
    if price is None or cash is None:
        raise Issue("UNKNOWN", "MISSING_CONTROL_STATUS")
    check(price in {"PASS", "FAIL", "UNKNOWN"} and cash in {"PASS", "FAIL", "UNKNOWN"}, "INVALID_CONTROL_STATUS")
    expected = "FAIL" if bad else "PASS"
    check(price == expected or (price == "UNKNOWN" and not bad), "CONTROL_PRICE_STATUS_MISMATCH")
    if cash != "UNKNOWN":
        slack = packet.cash - packet.reserve - prior
        check(packet.prior_status == "PASS" and whole(control, "slack_micro") == slack
              and cash == ("FAIL" if slack < 0 else "PASS"), "CONTROL_CASH_STATUS_MISMATCH")
    return price, cash


def costs_at(key: tuple[str, str], book: Book, b: int) -> tuple[dict, list[dict]]:
    total, annual_buys, annual_sells, previous = Costs(), Costs(), Costs(), 0
    failed, breaks = [], []
    for month, packet in enumerate(book.packets, 1):
        executions = _filled(list(packet.rows))
        buys = aggregate(cost(e.close, e.quantity, b) for _, e in executions if e.quantity > 0)
        sells = aggregate(cost(e.close, e.quantity, b) for _, e in executions if e.quantity < 0)
        bad = [(o, e) for o, e in executions if e.guard.last_bp is not None and b > e.guard.last_bp]
        control = book.controls.get((str(month), b))
        if control is None:
            raise Issue("UNKNOWN", f"MISSING_PACKET_CONTROL/{month}/{b}")
        price, cash = _cost_check(control, buys, sells, previous, len(bad), packet)
        if price != "PASS":
            breaks.append((packet.date, "PRICE", price))
        if cash != "PASS":
            breaks.append((packet.signal, "RESERVE", cash))
        failed.extend(bad)
        annual_buys = annual_buys.plus(buys)
        annual_sells = annual_sells.plus(sells)
        total = total.plus(buys).plus(sells)
        previous += buys.total + sells.total

    first = min((o.date for o, _ in failed), default="")
    first_break = min((day for day, _, _ in breaks), default="")
    first_types = "|".join(f"{kind}_{state}" for day, kind, state in sorted(set(breaks)) if day == first_break)
    expected_joint = book.joint_last is not None and b <= book.joint_last
    grid_status = "FAIL" if any(state == "FAIL" for _, _, state in breaks) else "UNKNOWN" if breaks else "PASS"
    known_joint = grid_status == "PASS" and expected_joint
    if book.joint_status != "UNKNOWN":
        check((grid_status == "PASS") == expected_joint, "JOINT_GRID_MISMATCH")
    row = {
        "year": key[0], "model": key[1], "bp": b, **fields(total), "conflicts": len(failed), "first_fail_date": first,
        "status": "OK", "reason": "" if known_joint else (first_types or "JOINT_DOMAIN_UNKNOWN"),
        "scope": "CONDITIONAL" if known_joint else "MECHANICAL",
        "joint_grid_status": grid_status, "first_joint_break_date": first_break, "first_joint_break_types": first_types,
        "first_fail_keys": "|".join(o.security for o, _ in failed if o.date == first),
        "recorded": len(_filled(book.orders)), "missing": len(book.orders) - len(_filled(book.orders)),
        **{f"{side}_{field}": value for side, part in (("buy", annual_buys), ("sell", annual_sells))
           for field, value in fields(part).items() if field in {"exact_price_micro", "tick_extra_micro", "fee_delta_micro"}},
    }
    events = [{**limit_row(key, o), "bp": b, "added_cents": cost(e.close, e.quantity, b).rounded // (abs(e.quantity) * BP)}
              for o, e in failed if o.date == first]
    return row, events


def groups_10(label: dict, order_rows: list[Order]) -> list[dict]:
    executions = _filled(order_rows)
    all_costs = aggregate(cost(e.close, e.quantity, 10) for _, e in executions)
    out = []
    for band, lower, upper in BANDS:
        chosen = [e for _, e in executions if e.close >= lower and (upper is None or e.close < upper)]
        group = aggregate(cost(e.close, e.quantity, 10) for e in chosen)
        contribution = group.tick / all_costs.tick if chosen and all_costs.tick else None
        out.append({
            **label, "band": band, "lower_cents": lower, "upper_cents_exclusive": upper, "bp": 10,
            "recorded": len(chosen), **fields(group),
            "contribution_to_total_tick_q": str(contribution) if contribution is not None else "",
            "status": "OK" if chosen else "UNKNOWN", "reason": "" if chosen else "EMPTY_PRICE_GROUP",
        })
    return out


def _example_row(key: tuple[str, str], order: Order, e: Execution) -> dict:
    c = cost(e.close, e.quantity, 10)
    tick = c.rounded // (e.quantity * BP)
    return {
        **limit_row(key, order), "bp": 10, "added_cents": tick, "hypothetical_price_cents": e.close + tick,
        "new_price_within_limit": int(e.close + tick <= order.limit), **fields(c),
    }


def illustrative_pair(books: dict[tuple[str, str], Book]) -> list[dict]:
    """Первая по дате внутрипакетная инверсия центов и б.п. для двух покупок"""

    chronological = sorted((p.date, key, p) for key, book in books.items() for p in book.packets)
    for _, key, p in chronological:
        candidates = sorted(_filled(list(p.rows)), key=lambda a: (a[1].close, a[0].security))
        low = [(o, e) for o, e in candidates if 2000 <= e.close < 5000 and e.quantity > 0]
        high = [(o, e) for o, e in candidates if e.close >= 10000 and e.quantity > 0]
        for lo, a in low:
            for hi, b in high:
                first, second = _example_row(key, lo, a), _example_row(key, hi, b)
                if (first["new_price_within_limit"] and second["new_price_within_limit"]
                        and first["added_cents"] < second["added_cents"]
                        and Fraction(first["realized_price_bp"]) > Fraction(second["realized_price_bp"])):
                    return [first, second]
    return []
