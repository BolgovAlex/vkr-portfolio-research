"""Полная граница между внешним взносом и продажами учебного счета."""

from r195 import feed


def _at_cap(positions, cap):
    sells = {}
    turnover = loss = maximum = 0
    for name, quantity, unit, cost, must_exit in positions:
        kept = 0 if must_exit else min(quantity, cap // unit)
        cut = quantity - kept
        if cut:
            sells[name] = cut
            turnover += cut * unit
            loss += cut * cost
        maximum = max(maximum, kept * unit)
    return sells, turnover, loss, maximum


def frontier(s, rule, bp):
    """Вернуть все недоминируемые пары для исходно допустимой доли акций."""
    try:
        feed.validate(s)
        feed.require(rule is not None, "нет правила", "UNKNOWN")
        feed.require(rule in feed.RULES, "ограничения")
        feed.band(bp)
    except ValueError as exc:
        if str(exc).startswith("UNKNOWN "):
            return {"status": "UNKNOWN", "reason": "MISSING_INPUT", "points": []}
        raise

    nav = s["nav"]
    active = set(s["active"])
    positions = [
        (name, quantity, s["marks"][name] * feed.CENT, feed.cost(s["marks"][name], bp),
         rule == "exit" and name not in active)
        for name, quantity in sorted(s["old"].items())
    ]
    equity = sum(quantity * unit for _, quantity, unit, _, _ in positions)
    if 10 * equity > 8 * nav:
        return {"status": "UNKNOWN", "reason": "INITIAL_TOTAL_LIMIT", "points": []}

    cap = max((quantity * unit for _, quantity, unit, _, exits in positions if not exits), default=0)
    points = []
    best_deposit = None
    while True:
        sells, turnover, loss, maximum = _at_cap(positions, cap)
        required = max(0, 10 * maximum - nav + loss)
        deposit = (required + feed.CENT - 1) // feed.CENT * feed.CENT
        if best_deposit is None or deposit < best_deposit:
            feed.sells(s, sells)
            points.append({"deposit": deposit, "turnover": turnover, "sells": sells})
            best_deposit = deposit
        if best_deposit == 0:
            return {"status": "PASS", "points": list(reversed(points))}

        # Улучшение требует убрать хотя бы цент из лучшего взноса
        # При меньшем максимуме расходы могут только расти
        cap = (nav + best_deposit - feed.CENT - loss) // 10


def _endpoints(result):
    if result["status"] != "PASS":
        return None
    first, last = result["points"][0], result["points"][-1]
    return {
        "points": len(result["points"]),
        "zero_deposit_turnover": first["turnover"],
        "minimum_turnover": last["turnover"],
        "deposit_at_minimum_turnover": last["deposit"],
        "avoidable_turnover": first["turnover"] - last["turnover"],
    }


def study():
    cases = {key: frontier(s, rule, bp) for key, s, rule, bp in feed.cases()}
    primary = {}
    for book in feed.POLICIES:
        for mode in feed.MODES:
            key = f"{book}/{mode}"
            caps = _endpoints(cases[f"{key}/caps/10"])
            exit_ = _endpoints(cases[f"{key}/exit/10"])
            extra = None
            if caps is not None and exit_ is not None:
                extra = exit_["zero_deposit_turnover"] - caps["zero_deposit_turnover"]
            primary[key] = {"caps": caps, "exit": exit_, "exit_extra_turnover_without_deposit": extra}

    return {
        "cases": cases,
        "summary": {
            "pass": sum(result["status"] == "PASS" for result in cases.values()),
            "unknown": sum(result["status"] == "UNKNOWN" for result in cases.values()),
            "points": sum(len(result["points"]) for result in cases.values()),
            "primary_10bp": primary,
        },
    }
