"""Разовый подсчет допусков с проверкой крайних состояний счета"""

from dataclasses import dataclass

from r140 import feed
from r140.results.sol_2.api import Invalid, choose


KINDS = ("STOP", "EMPTY", "SELL", "BUY", "MIXED")
PHASES = ("NOW", "PARTIAL", "FULL")
COUNTS = {"STRICT": 107, "LATE": 30}


@dataclass(frozen=True)
class Case:
    end: str
    kind: str
    classes: dict


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def extreme_permit(t, remaining, mode):
    """Проверить денежные проводки и позиции в крайних вариантах исполнения"""
    s = t["state"]
    prices = {i: s["prices"][i] / feed.V for i in s["known"]}
    buys = feed.total(prices[i] * s["delta"][i] for i in t["buy"])
    starting_sales = s["e"] + feed.total(prices[i] * -s["delta"][i] for i in t["sell"])
    paid = (1 + feed.previous.BUY) * buys
    opening_low = 1 - s["e"] - feed.total(prices[i] * s["before"][i] for i in s["known"]) - s["X"]
    if paid > opening_low:
        return False
    final_positions = {i: p * s["target"][i] for i, p in prices.items()}
    if any(s["c"][i] > s["w"][i] for i in s["held"]):
        return False

    def fits(unfilled):
        restored = {i: prices[i] * n for i, n in zip(t["sell"], unfilled, strict=True)}
        sold = starting_sales - feed.total(restored.values())
        capital = 1 - feed.previous.BUY * buys - feed.SELL * sold
        positions = {i: v + restored.get(i, 0) for i, v in final_positions.items()}
        return (
            capital > 0
            and s["X"] + feed.total(positions.values()) <= feed.ALL * capital
            and max((*positions.values(), s["m"])) <= feed.ONE * capital
            and all(0 <= v and ((mode == "risk" and restored.get(i, 0) > 0) or v <= s["w"][i])
                    for i, v in positions.items())
        )

    # Общий потолок проверяется при полном остатке, а каждый продавец
    # при исполненных остальных продажах и своих еще открытых акциях
    zero = (0,) * len(remaining)
    if not fits(zero) or not fits(remaining):
        return False
    return all(fits(zero[:i] + (n,) + zero[i + 1:]) for i, n in enumerate(remaining) if n)


def observe(t):
    kind = t["kind"]
    require(kind in KINDS, "PACKAGE_KIND")
    classes = {}
    if kind == "MIXED":
        amounts = t["amounts"]
        require(bool(amounts) and all(type(n) is int and n > 0 for n in amounts) and bool(t["buy"]), "MIXED_SHAPE")
        zero = (0,) * len(amounts)
        singles = [zero[:i] + (1,) + zero[i + 1:] for i in range(len(amounts))]
        for mode in feed.MODES:
            result, remaining = choose(t, mode)

            def checked(vector):
                by_formula = feed.permit(t, vector, mode)
                require(by_formula == extreme_permit(t, vector, mode), "EXTREME_MISMATCH")
                return by_formula

            require(checked(zero), "FULL_CONFIRMATION_REFUSED")
            require(checked(remaining), "ADMITTED_REMAINDER_REFUSED")
            opening = checked(amounts)
            one_checks = [checked(vector) for vector in singles]
            one_possible = any(one_checks)
            phase = "NOW" if opening else "PARTIAL" if one_possible else "FULL"
            require(result["phase"] == phase and bool(result["max_count"]) == one_possible, "PHASE_MISMATCH")
            classes[mode] = result
        strict, risk = (classes[k] for k in feed.MODES)
        require(PHASES.index(risk["phase"]) <= PHASES.index(strict["phase"])
                and risk["max_count"] >= strict["max_count"], "MODE_NESTING")
    return Case(t["state"]["end"], kind, classes)


def read(root):
    rows = []
    try:
        previous_end = ""
        for t in feed.walk(root):
            s = t["state"]
            require(previous_end < s["end"] and s["day"] < s["end"], "CALENDAR_ORDER")
            rows.append(observe(t))
            previous_end = s["end"]
    except Invalid as error:
        return rows, error.args[0]
    except (ValueError, KeyError, TypeError, ArithmeticError, RuntimeError, OSError) as error:
        return rows, "INPUT_" + type(error).__name__.upper()
    strict = sum(r.end <= feed.STRICT_END for r in rows)
    counts = (strict, len(rows) - strict)
    return rows, None if counts == tuple(COUNTS.values()) else "CALENDAR_COUNT"
