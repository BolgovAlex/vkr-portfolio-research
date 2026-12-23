"""Точная проверка кассы по правилам R20 для диагностики"""

from fractions import Fraction


def restrict(rules, key, instruments, goals, settled):
    """Вернуть диагностические строки и резервы покупок в USD"""
    available = Fraction(settled)
    orders = [rules.raw_order((*key, issue), instruments[issue], goals[issue]) for issue in sorted(instruments)]
    checked = rules.submit_packet(key, orders, available)
    rows, reserve, final_reserve = [], Fraction(), Fraction()
    for order, outcome in zip(orders, checked, strict=True):
        sid = order.key[-1]
        _, _, _, raw, sent, _ = outcome
        rows.append(dict(security_id=sid, raw=raw, cash_limited=sent, limit_cents=order.limit_cents))
        if raw > 0:
            reserve += Fraction(raw * order.limit_cents, 100) * rules.FEE_FACTOR
        if sent > 0:
            final_reserve += Fraction(sent * order.limit_cents, 100) * rules.FEE_FACTOR
    return rows, dict(settled_usd=available, before_reserve_usd=reserve, after_reserve_usd=final_reserve,
                      free_after_reserve_usd=available-final_reserve)
