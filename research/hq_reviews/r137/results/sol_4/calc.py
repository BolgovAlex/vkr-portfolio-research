"""Проверка готового пакета на цене проектирования"""

from math import fsum, ulp

from r137 import feed
from r137.results.sol_4.api import FEE, ISSUE_CAP, SHIFT, STOCK_CAP, TOL, constraints, prepare

ROUNDOFF = 8 * ulp(1.0)


def direct(order, mode, shift):
    """Проверка через суммы сторон после сдвига, с комиссией на каждую сторону"""
    pay = (1 + shift) * order.B
    receive = (1 - shift) * order.S
    buy_fee, sell_fee = FEE * pay, FEE * receive
    immediate = fsum((order.cash_before, -pay, -buy_fee))
    final = fsum((immediate, receive, -sell_fee))
    capital = fsum((1.0, -buy_fee, -sell_fee, -shift * order.B, -shift * order.S))
    return (
        immediate if mode == "delayed" else fsum((capital, -order.stock)),
        STOCK_CAP * capital - order.stock,
        ISSUE_CAP * capital - order.largest,
    ), capital, final


def measure(s, name, mode, method):
    order = prepare(s, name, mode, method)
    linked_sales = fsum(order.linked_sales)
    B, S = order.B, order.S
    plan = s["plans"][name, mode][method]
    checks = constraints(order, mode)
    cash, total, issue = (case.threshold() for case in checks)
    joint = min(cash, total, issue)
    margins = tuple(case.margin(SHIFT) for case in checks)
    explicit, capital, final_cash = direct(order, mode, SHIFT)

    computed = B, S, order.stock, B + S, capital, final_cash
    expected = tuple(plan[key] for key in ("B", "S", "F", "turn", "A", "cash"))
    if any(abs(a - b) > TOL for a, b in zip(computed, expected, strict=True)):
        raise ValueError("PREPARED_PACKAGE_BALANCE")
    if any(abs(a - b) > ROUNDOFF for a, b in zip(margins, explicit, strict=True)):
        raise ValueError("DIRECT_PRICE_CHECK")
    weakest = min(*margins, *explicit)
    if weakest < -TOL - ROUNDOFF:
        raise ValueError("LIMIT_AT_DESIGN_PRICE")

    # Численно нулевая статическая касса сама по себе не связывает сдвиг
    sensitive = tuple(case for case in checks if case.slope > 0)
    binding = tuple(case.name for case in sensitive if abs(case.margin(joint)) <= TOL) if joint < 1 else ()
    exact_pass = min(margins) >= 0
    direct_exact = min(explicit) >= 0
    return {
        "buys": B, "linked_sales": linked_sales, "forced_sales": order.forced_sale, "sales": S,
        "traded": B + S > 0,
        "cash_limit": cash, "total_limit": total, "issue_limit": issue, "joint_limit": joint,
        "exact_pass": exact_pass, "tolerance_only": not exact_pass,
        "roundoff_disagreement": exact_pass != direct_exact,
        "threshold_at_design": any(abs(case.margin(SHIFT)) <= TOL for case in sensitive),
        "ahead_of_design": all(case.margin(SHIFT) > TOL for case in sensitive),
        "binding": binding,
    }


def on_signal(s):
    """Зафиксировать кассу и допустимую цену до получения actual"""
    return {
        (name, mode, method): measure(s, name, mode, method)
        for name in feed.RULES
        for mode in feed.MODES
        for method in feed.METHODS
    }
