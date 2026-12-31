"""Последовательный расчет условного счета E"""

from math import fsum, isclose

from r131 import feed
from r131.results.sol_2.api import _limits, advance, align


INITIAL_NAV = 100_000.0


def plan(job, positions, prior_targets, entered):
    """Зафиксировать цели E и обе стороны оборота до оценки месяца"""
    keys = job["keys"]
    c, e = align(job, positions)
    x, turnover, fee, _ = _limits(feed.equal(len(keys), c, e), c, e)
    linked = set(job["links"].values())
    exits = {key: value for key, value in positions.items() if key not in linked and value > 0}
    buys = fsum(max(0.0, goal - held) for goal, held in zip(x, c))
    sells = fsum((e, *(max(0.0, held - goal) for goal, held in zip(x, c))))
    old_targets, old_exits = align(job, prior_targets)
    turnover_from_targets = fsum((old_exits, *(abs(goal - held) for goal, held in zip(x, old_targets))))
    if not keys:
        kind = "CASH"
    elif not entered:
        kind = "FIRST_ENTRY"
    elif not prior_targets:
        kind = "RETURN_AFTER_CASH"
    else:
        kind = "REBALANCE"
    return {
        "x": x, "targets": dict(zip(keys, x)), "aligned": dict(zip(keys, c)), "exits": exits,
        "type": kind, "buys": buys, "sells": sells, "exit_weight": e, "turnover": turnover,
        "fee": fee, "turnover_from_targets": turnover_from_targets,
    }


def reconcile(before, decision, book, returns):
    """Сверить проводку из прежней кассы и прежней стоимости акций в USD"""
    nav = before["nav"]
    buy = nav * decision["buys"]
    sell = nav * decision["sells"]
    exits = nav * decision["exit_weight"]
    fee = nav * book["fee"]
    pnl = nav * fsum(x * value for x, value in zip(decision["x"], returns) if value is not None)
    stocks_in = nav * fsum(before["positions"].values())
    stocks_out = book["nav"] * fsum(book["positions"].values())
    residuals = (
        fsum((nav, -before["cash"], -stocks_in)),
        fsum((before["cash"], sell, -buy, -fee, -book["cash"])),
        fsum((stocks_in, buy, -sell, pnl, -stocks_out)),
        fsum((nav, pnl, -fee, -book["nav"])),
        fsum((book["cash"], stocks_out, -book["nav"])),
    )
    residual = max(map(abs, residuals))
    if residual > max(1e-8, 1e-12 * max(nav, book["nav"])) or not isclose(
        fsum((decision["buys"], decision["sells"])), book["turnover"], abs_tol=1e-12, rel_tol=1e-12
    ):
        raise ValueError("Оборот или деньги разошлись в сверке счета")
    return {
        "start_cash_usd": before["cash"], "end_cash_usd": book["cash"], "buy_usd": buy, "sell_usd": sell,
        "exit_usd": exits, "fee_usd": fee, "valuation_pnl_usd": pnl, "max_balance_error_usd": residual,
    }


def walk(jobs, open_outcomes, grid, *, reveal_terminal=True):
    """Сначала план, затем оценка. Обе ветви имеют одну историю до пропуска"""
    source = iter(jobs)
    outcome_source = None
    outcome_unavailable = False
    state = {"nav": INITIAL_NAV, "cash": INITIAL_NAV, "positions": {}}
    prior_targets = {}
    entered = False
    first_unknown = None
    for index, (day, end) in enumerate(grid):
        error_stage = "SIGNAL"
        row = {
            "day": day, "end": end, "before": state, "first_unknown": first_unknown,
            "ready": None, "decision": None, "after": None, "strict": "UNKNOWN" if first_unknown else "OK",
        }
        try:
            job = next(source, None)
            if job is None or (job["day"], job["end"]) != (day, end):
                raise ValueError("Пропуск или сдвиг сигнала")
            keys, ready = job["keys"], job["ready"]
            if type(ready) is not bool or bool(keys) != ready:
                raise ValueError("Статус допуска и состав расходятся")
            row["ready"] = ready
            error_stage = "PLAN"
            decision = plan(job, state["positions"], prior_targets, entered)
            row["decision"] = decision
            if not reveal_terminal and index == len(grid) - 1:
                yield row | {"status": "SIGNAL", "reason": "BEFORE_OUTCOME"}
                return

            error_stage = "OUTCOME"
            packet = None
            if not outcome_unavailable:
                try:
                    if outcome_source is None:
                        outcome_source = iter(open_outcomes())
                    packet = next(outcome_source, None)
                except OSError:
                    outcome_unavailable = True
            if packet is not None and (packet["start"], packet["day"]) != (day, end):
                raise ValueError("Сдвиг правого края оценки")
            returns = feed.actual(job, packet) if packet is not None and ready else (None,) * len(keys)
            error_stage = "POST"
            book = advance(job, state["nav"], state["positions"], decision["x"], returns)
            money = reconcile(state, decision, book, returns)
            missing = tuple(key for key, x, r in zip(keys, decision["x"], returns) if x > 0 and r is None)
            leaving = {key: packet["rows"][key].get("leaving") for key in missing} if packet is not None else {}
            status = "OUTCOME_SOURCE_UNAVAILABLE" if outcome_unavailable else (
                "OUTCOME_UNAVAILABLE" if packet is None else "MISSING_POSITIVE_RETURN"
            )
            if missing and first_unknown is None:
                first_unknown = {"day": day, "end": end, "reason": status, "count": len(missing),
                                 "weight": book["missing_weight"]}
            state = {key: book[key] for key in ("nav", "cash", "positions")}
            prior_targets = decision["targets"]
            entered = entered or ready
            yield row | {
                "after": book, "ledger": money, "missing": missing, "missing_leaving": leaving,
                "status": "FLAT" if first_unknown else "STRICT", "strict": "UNKNOWN" if first_unknown else "OK",
                "reason": status if missing else "AFTER_UNKNOWN" if first_unknown else "OK",
                "first_unknown": first_unknown,
            }
        except (ValueError, KeyError, TypeError, OSError, ArithmeticError) as error:
            yield row | {
                "status": "STOP", "reason": f"{error_stage}_ERROR", "strict": "UNKNOWN" if first_unknown else "STOP",
                "error_type": type(error).__name__, "detail": str(error),
            }
            return


def path(root, *, through=feed.LAST, reveal_terminal=True):
    if through not in feed.DAYS:
        raise ValueError("Дата вне календаря сигналов R131")
    index = feed.DAYS.index(through)
    grid = tuple(zip(feed.DAYS[:index + 1], feed.CALENDAR[1:index + 2], strict=True))
    outcome_limit = grid[-1][1] if reveal_terminal else through
    return walk(feed.jobs(root, through=through), lambda: feed.outcomes(root, through=outcome_limit),
                grid, reveal_terminal=reveal_terminal)
