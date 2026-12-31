"""Два последовательных прохода по отделенным сигналам и оценкам"""

from collections import Counter
from itertools import product
from math import fsum, isfinite

from r131.results.sol_1.api import solve
from r131.results.sol_2.api import align
from r132 import feed
from r132.results.sol_2.api import (
    Account, BRANCH_DAY, GAP_TOL, MISSING_ENDS, NAV_TOL, VALUES, WEIGHT_TOL,
    apply_decision, apply_fixed, exposure, relative_error, weight_error,
)


FAILURES = (ValueError, KeyError, TypeError, OSError, ArithmeticError)
BOOKS = feed.BOOKS
SOLVE_LIMIT = 261
GRID = tuple(zip(feed.DAYS, feed.CALENDAR[1:], strict=True))
HORIZONS = ((BRANCH_DAY, 270, "strict"), (feed.END, 300, "flat"))


class CheckError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def require(condition, reason):
    if not condition:
        raise CheckError(reason)


def problem(day, stage, error, book=None, case=None):
    return {"day": day, "stage": stage, "reason": getattr(error, "reason", type(error).__name__),
            "book": book, "case": case}


def signal(stream, day, end):
    item = next(stream, None)
    if item is None:
        raise CheckError("RECORD_MISSING")
    job, orders, nodes = item
    require((job["day"], job["end"]) == (day, end) and set(orders) == set(BOOKS), "SIGNAL_CALENDAR")
    require(type(job["ready"]) is bool and job["ready"] == bool(job["keys"]), "SIGNAL_ADMISSION")
    return job, orders, nodes


def observed(stream, job, missing_ends):
    row = next(stream, None)
    if row is None:
        raise CheckError("OUTCOME_MISSING")
    require((row["start"], row["day"]) == (job["day"], job["end"]), "OUTCOME_CALENDAR")
    r = feed.actual(job, row)
    n = sum(value is None for value in r)
    require(n == int(job["end"] in missing_ends), "MISSING_GRID")
    return r


def archive_order(job, order, state):
    e, turnover, fee = exposure(job, state, order["x"])
    require(relative_error(state.nav, order["nav"]) <= NAV_TOL, "ARCHIVE_INPUT_NAV")
    require(order["prior"] == ("FLAT" if state.substitutions else "STRICT"), "ARCHIVE_INPUT_PHASE")
    require(abs(e - order["exit"]) <= WEIGHT_TOL, "ARCHIVE_EXIT")
    require(abs(turnover - order["turnover"]) <= WEIGHT_TOL, "ARCHIVE_TURNOVER")
    require(abs(fee - order["fee"]) <= WEIGHT_TOL, "ARCHIVE_FEE")


def archive_horizon(account, row, end, months):
    require(account.end == end and account.months == months == row["months"], "CONTROL_MONTHS")
    require(relative_error(account.nav, row["nav"]) <= NAV_TOL, "CONTROL_NAV")
    require(account.substitutions == row["substitutions"], "CONTROL_SUBSTITUTIONS")
    require(abs(account.turnover - row["turnover"]) <= WEIGHT_TOL, "CONTROL_TURNOVER")
    require(abs(account.fees - row["fees"]) <= max(WEIGHT_TOL, NAV_TOL * row["fees"]), "CONTROL_FEES")


def control(records, outcomes, expected, calendar, *, grid=GRID, missing_ends=MISSING_ENDS, horizons=HORIZONS) -> dict:
    """Сверить полный записанный путь и отдельно механический нулевой контроль"""
    active = {book: (Account(), Account()) for book in BOOKS}
    source, tape = iter(records), iter(outcomes)
    issues, checkpoints = [], {}
    differences = dict(archive_input_nav=0.0, fixed_x=0.0, fixed_nav=0.0, closing_positions=0.0)
    n_signals = n_ready = 0

    for day, end in grid:
        try:
            job, orders, _ = signal(source, day, end)
            n_signals += 1
            n_ready += int(job["ready"])
        except FAILURES as error:
            issues.append(problem(day, "CONTROL_SIGNAL", error))
            break
        points = {}
        for book, (exact, fixed) in tuple(active.items()):
            order = orders[book]
            try:
                archive_order(job, order, exact)
                archive_order(job, order, fixed)
                point = feed.fixed(job, order, fixed.positions)
                dx = weight_error(point["x"], order["x"])
                require(dx <= WEIGHT_TOL, "CONTROL_FIXED_TARGET")
                differences["fixed_x"] = max(differences["fixed_x"], dx)
                differences["archive_input_nav"] = max(
                    differences["archive_input_nav"], relative_error(exact.nav, order["nav"]),
                    relative_error(fixed.nav, order["nav"]),
                )
                points[book] = point
            except FAILURES as error:
                issues.append(problem(day, "CONTROL_PLAN", error, book))
                del active[book]
        if not active:
            break
        try:
            r = observed(tape, job, missing_ends)
        except FAILURES as error:
            issues.append(problem(day, "CONTROL_OUTCOME", error))
            break
        for book, (exact, fixed) in tuple(active.items()):
            try:
                exact_next = apply_decision(job, exact, orders[book]["x"], r, 0)
                fixed_next = apply_fixed(job, fixed, points[book], r, 0)
                expected_row = calendar[day, book]
                require(
                    expected_row["end"] == end and expected_row["ready"] == str(job["ready"])
                    and expected_row["prior"] == orders[book]["prior"]
                    and expected_row["status"] == ("FLAT" if exact_next.substitutions else "STRICT")
                    and int(expected_row["missing"]) == exact_next.substitutions - exact.substitutions,
                    "CONTROL_ARCHIVE_CALENDAR",
                )
                dn = relative_error(fixed_next.nav, exact_next.nav)
                dx = weight_error(
                    [exact_next.positions[key] for key in job["keys"]],
                    [fixed_next.positions[key] for key in job["keys"]],
                )
                require(dn <= NAV_TOL and dx <= WEIGHT_TOL, "CONTROL_FIXED_CLOSE")
                require(fixed_next.substitutions == exact_next.substitutions, "CONTROL_FIXED_MISSING")
                differences["fixed_nav"] = max(differences["fixed_nav"], dn)
                differences["closing_positions"] = max(differences["closing_positions"], dx)
                active[book] = (exact_next, fixed_next)
            except FAILURES as error:
                issues.append(problem(day, "CONTROL_CLOSE", error, book))
                del active[book]
        for edge, months, mode in horizons:
            if end != edge:
                continue
            checkpoints[end] = {}
            for book, (exact, fixed) in active.items():
                try:
                    for state in (exact, fixed):
                        archive_horizon(state, expected[mode]["books"][book], end, months)
                    checkpoints[end][book] = exact
                except FAILURES as error:
                    issues.append(problem(day, "CONTROL_HORIZON", error, book))
    return {
        "checkpoints": checkpoints, "issues": issues, "max_error": differences,
        "signals": n_signals, "ready": n_ready,
    }


class SolveBudget:
    def __init__(self, solver=solve, limit=SOLVE_LIMIT):
        self.solver = solver
        self.limit = limit
        self.calls = Counter()

    def __call__(self, case, book, matrix, c, e):
        require(case in VALUES and book in ("H", "B", "M"), "SOLVE_SCOPE")
        require(self.calls.total() < self.limit, "SOLVE_BUDGET")
        self.calls[case, book] += 1
        return self.solver(matrix, c, e, "MV" if book == "M" else "LOG")


def matrices(job, nodes, books):
    values, errors = {}, {}
    past = {"H", "M"} & books
    if past:
        try:
            common = feed.scenarios(job, feed.historical(job))
            values.update(dict.fromkeys(past, common))
        except FAILURES as error:
            errors.update(dict.fromkeys(past, error))
    if "B" in books:
        try:
            values["B"] = feed.scenarios(job, nodes)
        except FAILURES as error:
            errors["B"] = error
    return values, errors


def verify_target(job, state, x):
    _, _, fee = exposure(job, state, x)
    a = 1 - fee
    require(all(0 <= weight <= 0.1 * a + WEIGHT_TOL for weight in x)
            and fsum(x) <= 0.8 * a + WEIGHT_TOL, "ADAPTIVE_TARGET_LIMIT")


def dynamic_target(job, book, case, state, matrix, budget):
    c, e = align(job, state.positions)
    if not job["ready"]:
        return ()
    if book == "E":
        return feed.equal(len(c), c, e)
    result = budget(case, book, matrix[book], c, e)
    require(isfinite(result["gap"]) and 0 <= result["gap"] <= GAP_TOL, "SOLVE_GAP")
    _, turnover, fee = exposure(job, state, result["x"])
    require(
        abs(turnover - result["turnover"]) <= WEIGHT_TOL and abs(fee - result["fee"]) <= WEIGHT_TOL,
        "SOLVE_FEE",
    )
    return result["x"]


def preview_targets(job, orders, nodes, mechanical, adaptive, budget, common, issues, differences):
    """Зафиксировать все решения даты при закрытом потоке исходов"""
    day = job["day"]
    fixed_plans, adaptive_x = {}, {}
    same_points = {}
    for key, state in tuple(mechanical.items()):
        vector, book = key
        try:
            if not common or book not in same_points:
                point = feed.fixed(job, orders[book], state.positions)
                if common:
                    require(weight_error(point["x"], orders[book]["x"]) <= WEIGHT_TOL, "SHARED_FIXED_TARGET")
                    same_points[book] = point
            else:
                point = same_points[book]
            fixed_plans[key] = point
        except FAILURES as error:
            issues.append(problem(day, "FIXED_PLAN", error, book, vector))
            del mechanical[key]

    active_books = {book for _, book in adaptive}
    matrix, matrix_errors = matrices(job, nodes, active_books) if job["ready"] and not common else ({}, {})
    for key, state in tuple(adaptive.items()):
        value, book = key
        try:
            if book in matrix_errors:
                raise matrix_errors[book]
            x = orders[book]["x"] if common else dynamic_target(job, book, value, state, matrix, budget)
            verify_target(job, state, x)
            if value == 0:
                if common:
                    archive_order(job, orders[book], state)
                nx = relative_error(state.nav, orders[book]["nav"])
                dx = weight_error(x, orders[book]["x"])
                differences["zero_x"] = max(differences["zero_x"], dx)
                differences["zero_in_nav"] = max(differences["zero_in_nav"], nx)
                require(nx <= NAV_TOL and dx <= WEIGHT_TOL, "ADAPTIVE_ZERO_PLAN")
            adaptive_x[key] = x
        except FAILURES as error:
            issues.append(problem(day, "ADAPTIVE_PLAN", error, book, value))
            del adaptive[key]
    return fixed_plans, adaptive_x


def note_changes(seen, fixed_plans, adaptive_x, mechanical, adaptive, day, end, n):
    for key, plan in adaptive_x.items():
        value, book = key
        mech_key = ((value,) * n, book)
        fixed = fixed_plans.get(mech_key)
        zero_x = adaptive_x.get((0, book))
        checks = (
            ("target_vs_fixed", day, fixed is not None and weight_error(plan, fixed["x"]) > WEIGHT_TOL),
            ("target_vs_zero", day, zero_x is not None and weight_error(plan, zero_x) > WEIGHT_TOL),
        )
        for field, stamp, condition in checks:
            if condition:
                seen[key].setdefault(field, stamp)
        if key not in adaptive:
            continue
        for label, other in (("nav_vs_fixed", mechanical.get(mech_key)), ("nav_vs_zero", adaptive.get((0, book)))):
            if other is not None and relative_error(adaptive[key].nav, other.nav) > NAV_TOL:
                seen[key].setdefault(label, end)


def branches(records, outcomes, prefix, budget, *, grid, missing_ends=MISSING_ENDS):
    """Общая оценка применяется после выбора всех целей месяца"""
    n = len(missing_ends)
    vectors = tuple(product(VALUES, repeat=n))
    mechanical = {(vector, book): prefix[book] for vector in vectors for book in BOOKS}
    adaptive = {(case, book): prefix[book] for case in VALUES for book in BOOKS}
    seen = {key: {} for key in adaptive}
    issues = []
    differences = dict(zero_in_nav=0.0, zero_x=0.0, zero_end_nav=0.0)
    signals = 0
    source, tape = iter(records), iter(outcomes)
    for index, (day, end) in enumerate(grid):
        try:
            job, orders, nodes = signal(source, day, end)
            signals += 1
        except FAILURES as error:
            issues.append(problem(day, "BRANCH_SIGNAL", error))
            break
        fixed_plans, adaptive_x = preview_targets(
            job, orders, nodes, mechanical, adaptive, budget, index == 0, issues, differences,
        )
        if not fixed_plans and not adaptive_x:
            break
        try:
            r = observed(tape, job, missing_ends)
        except FAILURES as error:
            issues.append(problem(day, "BRANCH_OUTCOME", error))
            break
        coordinate = missing_ends.index(end) if end in missing_ends else None
        for key, point in fixed_plans.items():
            vector, book = key
            try:
                value = vector[coordinate] if coordinate is not None else 0
                mechanical[key] = apply_fixed(job, mechanical[key], point, r, value)
            except FAILURES as error:
                issues.append(problem(day, "FIXED_CLOSE", error, book, vector))
                del mechanical[key]
        for key, x in adaptive_x.items():
            value, book = key
            try:
                adaptive[key] = apply_decision(job, adaptive[key], x, r, value)
                if value == 0 and ((0,) * n, book) in mechanical:
                    dn = relative_error(adaptive[key].nav, mechanical[(0,) * n, book].nav)
                    differences["zero_end_nav"] = max(differences["zero_end_nav"], dn)
                    require(dn <= NAV_TOL, "ADAPTIVE_ZERO_CLOSE")
            except FAILURES as error:
                issues.append(problem(day, "ADAPTIVE_CLOSE", error, book, value))
                del adaptive[key]
        note_changes(seen, fixed_plans, adaptive_x, mechanical, adaptive, day, end, n)
    last = grid[-1][1]
    return {
        "fixed": {key: value for key, value in mechanical.items() if value.end == last},
        "adaptive": {key: value for key, value in adaptive.items() if value.end == last},
        "issues": issues, "signals": signals, "vectors": vectors, "first_changes": seen, "max_error": differences,
    }
