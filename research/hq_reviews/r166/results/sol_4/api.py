"""Проверка одного пакета и пакета с новым масштабом на одинаковом сдвиге"""

from fractions import Fraction

from r166 import feed


def _common_pass(row, plan, mode, r):
    """Допуск при общем r для всех замороженных позиций и любых u от 0 до c"""
    if min(plan["before"], plan["after"]) < 0:
        return False

    capital, frozen_total = plan["B"], row["U"]
    least_capital = capital + min(r, 0) * frozen_total
    if any(
        q * z > w * least_capital
        for q, z, w in zip(plan["q"], row["z"], row["w"], strict=True)
    ):
        return False

    if plan["K"] + (1 + (1 - feed.STOCK) * r) * frozen_total > feed.STOCK * capital:
        return False

    for c, goal in row["frozen"]:
        weight = goal if mode == "TARGET" else feed.ISSUE
        demand = c * (1 + (1 - weight) * r) - min(weight * r, 0) * (frozen_total - c)
        if demand > weight * capital:
            return False
    return True


def _counters(fields):
    return {
        book: {
            mode: {str(bp): dict.fromkeys(fields, 0) for bp in feed.BPS}
            for mode in feed.MODES
        }
        for book in feed.BOOKS
    }


def _measure(rows):
    result = _counters(("n", "passed", "actions", "buys", "lost", "rebuilt", "gained", "dropped"))
    comparison = _counters((
        "lots_changed", "pass_gained", "pass_dropped", "rebuilt_passed", "rebuilt_buys",
        "up_passed", "both_passed", "up_false", "both_false",
    ))
    for row in rows:
        plans = row["plans"]
        fixed = plans[feed.PRIMARY]
        for mode in feed.MODES:
            zero_pass = not feed.failures(row, fixed, mode, 0)
            for bp in feed.BPS:
                plan = plans[bp]
                fixed_pass = not feed.failures(row, fixed, mode, bp) if bp else zero_pass
                new_pass = fixed_pass if bp == feed.PRIMARY else not feed.failures(row, plan, mode, bp)
                fixed_action = fixed_pass and fixed["action"]
                new_action = new_pass and plan["action"]
                metrics = result[row["book"]][mode][str(bp)]
                metrics["n"] += 1
                metrics["passed"] += fixed_pass
                metrics["actions"] += fixed_action
                metrics["buys"] += fixed_pass and fixed["P"] > 0
                metrics["lost"] += zero_pass and not fixed_pass
                metrics["rebuilt"] += new_action
                metrics["gained"] += new_action and not fixed_action
                metrics["dropped"] += fixed_action and not new_action

                h = Fraction(bp, 10000)
                up = _common_pass(row, fixed, mode, h)
                both = up and _common_pass(row, fixed, mode, -h)
                extra = comparison[row["book"]][mode][str(bp)]
                extra["lots_changed"] += fixed["q"] != plan["q"]
                extra["pass_gained"] += new_pass and not fixed_pass
                extra["pass_dropped"] += fixed_pass and not new_pass
                extra["rebuilt_passed"] += new_pass
                extra["rebuilt_buys"] += new_pass and plan["P"] > 0
                extra["up_passed"] += up
                extra["both_passed"] += both
                extra["up_false"] += up and not fixed_pass
                extra["both_false"] += both and not fixed_pass
    return result, comparison


def stress(rows):
    """Счетчики общей сборки R166, по книге, правилу и уровню сдвига"""
    result, _ = _measure(rows)
    return result
