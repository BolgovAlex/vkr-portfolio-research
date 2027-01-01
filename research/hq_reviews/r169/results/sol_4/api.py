"""Сводка условных поручений R169 на одних и тех же входящих позициях"""

from r169 import feed


_CHANGES = ("changed", "turns", "more_turnover", "less_turnover")


def _plan(book, arm):
    plan = feed.trade(book, book["k"][arm])
    if not feed.fits(plan, book["risk"][arm]):
        raise ValueError("Выбранная ступень не проходит свой допуск")
    buys = sum(d for d in plan["d"] if d > 0)
    sales = book["e"] - sum(d for d in plan["d"] if d < 0)
    if plan["buys"] != buys or plan["sales"] != sales:
        raise ValueError("Оборот расходится с поручениями и отдельными выходами")
    return plan


def _changes(book, previous, robust):
    changed = False
    turns = 0
    scale_delta = robust["alpha"] - previous["alpha"]
    for x, before, after in zip(book["x"], previous["d"], robust["d"], strict=True):
        if after - before != scale_delta * x:
            raise ValueError("Разность поручений расходится с разностью позиций")
        changed |= after != before
        turns += before < 0 < after or after < 0 < before

    before_turnover = previous["buys"] + previous["sales"]
    after_turnover = robust["buys"] + robust["sales"]
    return {
        "changed": changed,
        "turns": turns,
        "more_turnover": after_turnover > before_turnover,
        "less_turnover": after_turnover < before_turnover,
    }


def _summarize(rows):
    result = {
        name: dict.fromkeys(("active", "gap", "cut", "mix_cut", *_CHANGES, "mix_endpoint_fail"), 0)
        for name in feed.BOOKS
    }
    mix_to_robust = {name: dict.fromkeys(_CHANGES, 0) for name in feed.BOOKS}
    for row in rows:
        if not row["ready"]:
            continue
        for name, summary in result.items():
            book = row["books"][name]
            k, risk = book["k"], book["risk"]
            max_plan, robust_plan, mix_plan = (
                _plan(book, arm) for arm in ("MAX", "ROBUST", "MIX")
            )
            summary["active"] += 1
            summary["gap"] += risk["ROBUST"] > risk["MAX"]
            summary["cut"] += k["ROBUST"] < k["MAX"]
            summary["mix_cut"] += k["ROBUST"] < k["MIX"]
            summary["mix_endpoint_fail"] += not all(
                feed.fits(mix_plan, risk[law]) for law in ("H", "B")
            )
            for plan, counts in ((max_plan, summary), (mix_plan, mix_to_robust[name])):
                for key, value in _changes(book, plan, robust_plan).items():
                    counts[key] += value
    return result, mix_to_robust


def orders(rows):
    """Счетчики общей сборки R169 по исходным книгам"""
    result, _ = _summarize(rows)
    return result
