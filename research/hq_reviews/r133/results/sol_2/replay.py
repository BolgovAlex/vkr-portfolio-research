"""Датированная выдача сохраненного счета в долях"""

from math import fsum, isfinite

from r131.results.sol_2.api import advance, align
from r133 import feed


START_NAV = 100_000.0
RATE = 0.0003
NAV_TOL = 1e-9
WEIGHT_TOL = 1e-10
FAILURES = (ValueError, KeyError, TypeError, OSError, ArithmeticError)


class WalkStop(ValueError):
    """Отказ общего шага с сохранением уже выданного префикса"""

    def __init__(self, day, end, stage, reason, book=None):
        super().__init__(f"{day} {stage} {reason}")
        self.day = day
        self.end = end
        self.stage = stage
        self.reason = reason
        self.book = book

    def public(self):
        return dict(day=self.day, end=self.end, stage=self.stage, reason=self.reason, book=self.book, status="STOP")


class CheckError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise CheckError(reason)


def check_order(job, order, state):
    """Сверить сохраненные цели и расходы только по состоянию на сигнале"""
    c, e = align(job, state["positions"])
    x = order["x"]
    require(len(x) == len(c) and all(isinstance(goal, (int, float)) and not isinstance(goal, bool)
                                     and isfinite(goal) and goal >= 0 for goal in x), "TARGET_SHAPE")
    buy = fsum(max(0.0, goal - held) for goal, held in zip(x, c))
    sell = fsum((e, *(max(0.0, held - goal) for goal, held in zip(x, c))))
    t = fsum((buy, sell))
    fee = RATE * t
    assets = 1 - fee
    require(0 < order["nav"] < float("inf") and abs(state["nav"] / order["nav"] - 1) <= NAV_TOL, "INPUT_NAV")
    require(state["prior"] == order["prior"], "INPUT_PHASE")
    require(abs(e - order["exit"]) <= WEIGHT_TOL, "INPUT_EXIT")
    require(abs(t - order["turnover"]) <= WEIGHT_TOL, "INPUT_TURNOVER")
    require(abs(fee - order["fee"]) <= WEIGHT_TOL, "INPUT_FEE")
    require(assets > 0 and fsum(x) <= 0.8 * assets + WEIGHT_TOL
            and all(goal <= 0.1 * assets + WEIGHT_TOL for goal in x), "TARGET_LIMIT")
    return buy, sell, e, fee


def money_error(state, forecast, portions, x, returns):
    """Сверка открытия, операций, доходности и закрытия в USD"""
    nav = state["nav"]
    buy, sell, _, fee = portions
    pnl = nav * fsum(goal * r for goal, r in zip(x, returns, strict=True) if r is not None)
    stocks_in = nav * fsum(state["positions"].values())
    stocks_out = forecast["nav"] * fsum(forecast["positions"].values())
    residuals = (
        fsum((nav, -state["cash"], -stocks_in)),
        fsum((state["cash"], nav * sell, -nav * buy, -nav * fee, -forecast["cash"])),
        fsum((stocks_in, nav * buy, -nav * sell, pnl, -stocks_out)),
        fsum((nav, pnl, -nav * fee, -forecast["nav"])),
        fsum((forecast["cash"], stocks_out, -forecast["nav"])),
    )
    return max(map(abs, residuals))


def _validate_close(job, state, portions, order, returns, result):
    x = order["x"]
    missing = fsum(goal for goal, r in zip(x, returns, strict=True) if r is None)
    require(result["missing_weight"] == missing, "MISSING_WEIGHT")
    require(set(result["positions"]) == set(job["keys"]), "END_POSITIONS")
    require(abs(result["fee"] - portions[3]) <= WEIGHT_TOL
            and abs(result["turnover"] - fsum(portions[:2])) <= WEIGHT_TOL, "END_FEE_OR_TURNOVER")
    cash_residual = money_error(state, result, portions, x, returns)
    require(isfinite(cash_residual) and cash_residual <= max(1e-8, max(state["nav"], result["nav"]) * 1e-12),
            "CASH_IDENTITY")
    return "FLAT" if state["prior"] == "FLAT" or missing > 0 else "STRICT"


def _stop(day, end, stage, error, book=None):
    reason = str(error) if isinstance(error, CheckError) else type(error).__name__
    return WalkStop(day, end, stage, reason, book)


def _before(states):
    return {book: dict(nav=state["nav"], positions=state["positions"].copy(), prior=state["prior"])
            for book, state in states.items()}


def _stream(root, grid, after):
    """Источник исходов физически ограничен запрошенным правым краем"""
    end_bound = grid[-1][1] if after else grid[-1][0]
    records = None
    outcomes = None
    states = {book: dict(nav=START_NAV, cash=START_NAV, positions={}, prior="STRICT") for book in feed.BOOKS}
    for index, (day, end) in enumerate(grid):
        try:
            if records is None:
                records = iter(feed.records(root, through=grid[-1][0]))
            packet = next(records, None)
            if packet is None:
                raise CheckError("RECORD_MISSING")
            job, orders, nodes = packet
            require((job["day"], job["end"]) == (day, end) and set(orders) == set(feed.BOOKS), "SIGNAL_CALENDAR")
            require(type(job["ready"]) is bool and job["ready"] == bool(job["keys"]), "SIGNAL_ADMISSION")
        except FAILURES as error:
            raise _stop(day, end, "SIGNAL", error) from None

        portions = {}
        for book in feed.BOOKS:
            try:
                portions[book] = check_order(job, orders[book], states[book])
            except FAILURES as error:
                raise _stop(day, end, "PLAN", error, book) from None
        before = _before(states)

        if not after and index == len(grid) - 1:
            yield job, orders, nodes, before, None
            return
        try:
            if outcomes is None:
                outcomes = iter(feed.outcomes(root, through=end_bound))
            response = next(outcomes, None)
            if response is None:
                raise CheckError("OUTCOME_MISSING")
            require((response["start"], response["day"]) == (day, end), "OUTCOME_CALENDAR")
            returns = feed.actual(job, response)
        except FAILURES as error:
            raise _stop(day, end, "OUTCOME", error) from None

        closed, next_states = {}, {}
        for book in feed.BOOKS:
            try:
                state, order = states[book], orders[book]
                result = advance(job, state["nav"], state["positions"], order["x"], returns)
                status = _validate_close(job, state, portions[book], order, returns, result)
                closed[book] = result | {"status": status}
                next_states[book] = dict(nav=result["nav"], cash=result["cash"],
                                         positions=result["positions"].copy(), prior=status)
            except FAILURES as error:
                raise _stop(day, end, "CLOSE", error, book) from None
        states = next_states
        yield job, orders, nodes, before, closed
