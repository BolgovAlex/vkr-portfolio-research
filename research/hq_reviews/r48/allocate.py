"""Распределение кассы только по заявкам, без входа с ценами последующего исполнения"""


def allocate(cash_micro, orders, rule):
    """orders - тройки security_id, исходное количество, цена лимита в центах"""
    if cash_micro < 0 or rule not in ("FLOOR", "REMAINDER"):
        raise ValueError("STOP: cash or rule")
    units = {}
    for sid, q, cents in orders:
        if sid in units or type(q) is not int or type(cents) is not int or min(q, cents) <= 0:
            raise ValueError(f"STOP: order {sid}")
        units[sid] = q, 10003 * cents
    if not units:
        raise ValueError("STOP: empty packet")
    reserve = sum(q * cost for q, cost in units.values())
    if cash_micro >= reserve:
        return {s: q for s, (q, _) in units.items()}
    blocks = {s: divmod(cash_micro * q, reserve) for s, (q, _) in units.items()}
    result = {s: n for s, (n, _) in blocks.items()}
    if rule == "REMAINDER":
        left = cash_micro - sum(n * units[s][1] for s, n in result.items())
        for s in sorted(units, key=lambda k: (-blocks[k][1], k)):
            q, price = units[s]
            if result[s] < q and price <= left:
                result[s] += 1
                left -= price
    return result
