"""Учет подтверждений по переданному порядку R171"""

from fractions import Fraction as Q

from r171 import feed
from r171.results.sol_2 import account

require = feed.require
ZERO = feed.ZERO
HALF = Q(1, 2)
STATUS = {"BASE": "base", "ROUTE": "route", "STOP": "stop", "UNKNOWN": "unknown"}
COUNTERS = (
    "active", "base", "route", "stop", "unknown", "completed",
    "tickets", "staged", "refused", "cancelled", "blocked_after_cancel",
)


def _balances(state):
    return state.positions, state.cash, state.due, state.fee


def _check_prefix(book, state, stage, mask, leg):
    require(stage.safe(mask), "Риск подтвержденного состава")
    expected = feed.previous.partial(book, stage.purchases(mask))
    cash = expected["cash"] + (expected["due"] if leg else ZERO)
    due = ZERO if leg else expected["due"]
    require(
        _balances(state) == (expected["y"], cash, due, expected["fee"]),
        "Сверка подтвержденного состава",
    )


def _cancel_half(plan, submitted, full):
    key = submitted.pending.key
    half = account.confirm(plan, submitted, key, HALF)
    before, during, after = submitted, half, full
    require(
        half.next_action == "WAIT_REMAINDER"
        and tuple(2 * x for x in during.positions)
        == tuple(a + b for a, b in zip(before.positions, after.positions, strict=True))
        and 2 * during.cash == before.cash + after.cash
        and 2 * during.fee == before.fee + after.fee
        and during.due == before.due == after.due,
        "Баланс половины поручения",
    )
    stopped = account.cancel(half, key)
    require(_balances(stopped) == _balances(half), "Проводки при отмене")
    return stopped.next_action == "STOP" and stopped.pending is None


def _execute_book(book, paths, counts):
    route = book["route"]
    status = route["status"]
    counts["active"] += 1
    counts[STATUS[status]] += 1
    if status in ("STOP", "UNKNOWN"):
        counts["refused"] += 1
        return

    stages = tuple(feed.Stage(book, paths, leg) for leg in (0, 1))
    orders = []
    for stage, leg in zip(stages, route["legs"], strict=True):
        indices = tuple(leg["order"])
        require(sorted(indices) == sorted(stage.order), "Полученный порядок")
        orders.append(tuple((i, stage.change[i]) for i in indices))
    plan = account.Plan(
        book["c"], book["e"], book["h"], book["z"], book["C"], book["S"], tuple(orders),
    )
    state = account.confirm_sales(plan, account.initial(plan), plan.gross_sales)
    counts["staged"] += int(bool(orders[1]))
    for leg, stage in enumerate(stages):
        if leg == 1 and state.due:
            state = account.credit(plan, state, state.due)
        mask = 0
        _check_prefix(book, state, stage, mask, leg)
        position = {i: bit for bit, i in enumerate(stage.order)}
        for i, _ in orders[leg]:
            submitted = account.submit(plan, state)
            require(
                submitted.pending.key == (leg, i) and _balances(submitted) == _balances(state),
                "Подача без проводки",
            )
            state = account.confirm(plan, submitted, (leg, i), feed.ONE)
            mask |= 1 << position[i]
            _check_prefix(book, state, stage, mask, leg)
            counts["tickets"] += 1
            counts["cancelled"] += 1
            counts["blocked_after_cancel"] += int(_cancel_half(plan, submitted, state))
        require(mask == stage.full, "Неполная очередь")
    require(
        state.next_action == "COMPLETE" and state.positions == book["z"] and state.due == ZERO,
        "Завершение счета",
    )
    counts["completed"] += 1


def execute(rows):
    results = {book: dict.fromkeys(COUNTERS, 0) for book in feed.BOOKS}
    for row in rows:
        if row["ready"]:
            for key, counts in results.items():
                _execute_book(row["books"][key], row["paths"], counts)
    return results
