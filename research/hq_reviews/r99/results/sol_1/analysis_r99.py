"""Выбор с готовой границы и проверка ее ближайших соседей"""

from collections import Counter
from fractions import Fraction

from archive import optional_int, require
from depth import check_group, depth_check, first_diagonal


def pareto_choice(pairs):
    if not pairs:
        return None, []
    equal = min(max(x, y) for x, y in pairs)
    least = min(x + y for x, y in pairs)
    return equal, sorted(pair for pair in pairs if sum(pair) == least)


def witness_row(year, x, y, move, tested_x, tested_y, issue, accepted):
    order = issue.order
    cash = issue.cash
    edge_cash = accepted.cash.get((issue.model, issue.month)) if cash is not None else None
    edge_level = depth_check(order, x if order.submitted > 0 else y) if order is not None else None
    edge_margin = None
    if edge_cash is not None:
        edge_margin = edge_cash.slack
    elif edge_level is not None and not edge_level.issues:
        edge_margin = issue.margin(level=edge_level)
    tested_margin = issue.margin()
    return dict(
        year=year, x=x, y=y, move=move, tested_x=tested_x, tested_y=tested_y,
        date=issue.date, model=issue.model, month=issue.month, phase=issue.phase,
        status=issue.status, constraint=issue.kind, margin_unit=issue.unit,
        edge_margin=edge_margin, tested_margin=tested_margin,
        deficit=max(0, -tested_margin) if tested_margin is not None else None,
        security_id=order.security_id if order is not None else None,
        side=("BUY" if order.submitted > 0 else "SELL") if order is not None else None,
        recorded_qty=order.qty if order is not None else None,
        recorded_price_cents=order.price_cents if order is not None else None,
        limit_cents=order.limit_cents if order is not None else None,
        step_cents=issue.level.step if issue.level is not None else None,
        edge_capacity_shares=edge_level.capacity if edge_level is not None else None,
        tested_capacity_shares=issue.level.capacity if issue.level is not None else None,
        edge_last_price_cents=edge_level.last_price if edge_level is not None else None,
        tested_last_price_cents=issue.level.last_price if issue.level is not None else None,
        cash_micro=cash.available if cash is not None else None,
        reserve_micro=cash.reserve if cash is not None else None,
        edge_prior_buy_micro=edge_cash.prior_buy if edge_cash is not None else None,
        edge_prior_sell_micro=edge_cash.prior_sell if edge_cash is not None else None,
        tested_prior_buy_micro=cash.prior_buy if cash is not None else None,
        tested_prior_sell_micro=cash.prior_sell if cash is not None else None,
    )


def neighbor(books, year, x, y, move, tested_x, tested_y, accepted):
    if min(tested_x, tested_y) < 0:
        return "OUTSIDE", "OUTSIDE", []
    result = check_group(books, tested_x, tested_y)
    return result.status, result.reason, [
        witness_row(year, x, y, move, tested_x, tested_y, issue, accepted) for issue in result.issues
    ]


def front_row(books, year, x, y):
    edge = check_group(books, x, y)
    left_status, left, left_rows = neighbor(books, year, x, y, "LEFT", x - 1, y, edge)
    down_status, down, down_rows = neighbor(books, year, x, y, "DOWN", x, y - 1, edge)
    if edge.status == "FAIL" or "PASS" in (left_status, down_status):
        status = "STOP"
    elif "UNKNOWN" in (edge.status, left_status, down_status):
        status = "UNKNOWN"
    else:
        status = "PASS"
    return dict(
        year=year, x=x, y=y, sum_usd=x + y, left_fail=left, down_fail=down,
        status=status, left_status=left_status, down_status=down_status,
        released_point_status=edge.status, released_point_issue=edge.reason,
    ), left_rows + down_rows


def book_boundaries(books, upper):
    rows = []
    for book in books:
        equal, below = first_diagonal(book, upper)
        if equal is None:
            status = "STOP" if below.status == "FAIL" else "UNKNOWN"
        else:
            status = "OK" if equal == 0 or below.status == "FAIL" else "UNKNOWN"
        rows.append(dict(
            year=book.year, model=book.model, status=status,
            equal_usd=equal if status == "OK" else None, first_confirmed_usd=equal,
            below_usd=equal - 1 if equal not in (0, None) else None,
            tested_status="OUTSIDE" if equal == 0 else below.status,
            tested_at=below.date, tested_why=below.reason, bounds_joint_diagonal=None,
        ))
    return rows


def adjacent_changes(year, pairs):
    rows = []
    for (x0, y0), (x, y) in zip(pairs, pairs[1:]):
        buy = x - x0
        sell = y0 - y
        rows.append(dict(
            year=year, x_prev=x0, y_prev=y0, x=x, y=y,
            extra_buy_usd=buy, lower_sell_usd=sell,
            sell_per_buy=Fraction(sell, buy), sum_change_usd=buy - sell,
        ))
    return rows


def demonstration_mismatches(points, year, upper, pairs, equal):
    coordinates = dict(
        EQUAL=(equal, equal), BELOW=(equal - 1, equal - 1), FULL=(upper, upper),
        LEFT=pairs[0], BOTTOM=pairs[-1],
    )
    mismatches = []
    for case, expected in coordinates.items():
        row = points.get((year, case))
        received = (optional_int(row["x"]), optional_int(row["y"])) if row is not None else None
        if received != expected:
            mismatches.append(dict(case=case, expected=expected, received=received))
    return mismatches


def analyze_year(year, books, frontier, points, price_conflicts):
    upper, intervals = frontier
    pairs = [(r.lo, r.y_min) for r in intervals if r.status == "PASS"]
    out = dict(front=[], constraints=[], ties=[], trades=[], books=book_boundaries(books, upper))
    equal, best = pareto_choice(pairs)
    choice = dict(
        year=year, status="UNKNOWN", equal_usd=None, opt_x=None, opt_y=None, saving_usd=None,
        sum_equal_usd=None, sum_opt_usd=None, saving_pct_of_equal=None,
        pareto_points=len(pairs), optimal_pairs=None, limiting_books=None, equal_below_fail=None,
        upper_usd=upper, evidence="",
    )
    out["choice"] = choice
    if price_conflicts:
        choice.update(status="STOP", evidence="CONFLICTING_EXECUTION_BASE")
        return out
    if not pairs:
        if all(r.status == "FAIL" for r in intervals):
            choice.update(status="STOP", evidence="NO_JOINT_FEASIBLE_POINT")
        else:
            choice.update(evidence="FRONTIER_UNKNOWN")
        return out

    for x, y in pairs:
        row, cases = front_row(books, year, x, y)
        out["front"].append(row)
        out["constraints"].extend(cases)
    if any(row["status"] == "STOP" for row in out["front"]):
        choice.update(status="STOP", evidence="FRONTIER_NEIGHBOR_MISMATCH")
        return out
    if any(r.status == "UNKNOWN" for r in intervals) or any(row["status"] == "UNKNOWN" for row in out["front"]):
        choice.update(evidence="FRONTIER_OR_NEIGHBOR_UNKNOWN")
        return out

    diag = check_group(books, equal, equal)
    below_status, below_fail, below_rows = neighbor(
        books, year, equal, equal, "EQUAL_BELOW", equal - 1, equal - 1, diag
    )
    out["constraints"].extend(below_rows)
    if "UNKNOWN" in (diag.status, below_status) or any(row["status"] == "UNKNOWN" for row in out["books"]):
        choice.update(evidence="DIAGONAL_UNKNOWN")
        return out
    if diag.status != "PASS" or below_status not in {"FAIL", "OUTSIDE"}:
        choice.update(status="STOP", evidence="DIAGONAL_NEIGHBOR_MISMATCH")
        return out
    if any(row["status"] != "OK" for row in out["books"]) or max(row["equal_usd"] for row in out["books"]) != equal:
        choice.update(status="STOP", evidence="INDIVIDUAL_DIAGONAL_MISMATCH")
        return out

    limits = []
    for row in out["books"]:
        row["bounds_joint_diagonal"] = row["equal_usd"] == equal
        if row["bounds_joint_diagonal"]:
            limits.append(row["model"])
    mismatches = demonstration_mismatches(points, year, upper, pairs, equal)
    choice["points_mismatches"] = mismatches
    if mismatches:
        status = "UNKNOWN" if any(item["received"] is None or None in item["received"]
                                  for item in mismatches) else "STOP"
        choice.update(status=status, evidence="DEMONSTRATION_POINTS_MISMATCH")
        return out

    x, y = best[0]
    saving = 2 * equal - x - y
    choice.update(
        status="OK", equal_usd=equal, opt_x=x, opt_y=y, saving_usd=saving,
        sum_equal_usd=2 * equal, sum_opt_usd=x + y,
        saving_pct_of_equal=Fraction(saving * 100, 2 * equal) if equal else None,
        optimal_pairs=len(best), limiting_books="|".join(limits), equal_below_fail=below_fail,
        evidence="FRONTIER_AND_NEAREST_NEIGHBORS",
    )
    out["ties"] = [
        dict(year=year, x=a, y=b, sum_usd=a + b, selected=(a, b) == (x, y)) for a, b in best
    ]
    out["trades"] = adjacent_changes(year, pairs)
    return out


def jump_example(combined, books):
    if not combined["trades"]:
        return None
    edge = max(combined["trades"], key=lambda row: row["lower_sell_usd"])
    x, y = edge["x"], edge["y"]
    reasons = [
        row for row in combined["constraints"] if row["move"] == "LEFT"
        and (row["year"], row["x"], row["y"]) == (edge["year"], x, y)
        and row["constraint"] == "RESERVE"
    ]
    if not reasons:
        return dict(edge=edge, cash=None, buy_changes=[])
    witness = reasons[0]
    book = next(book for book in books[edge["year"]] if book.model == witness["model"])
    changes = []
    for packet in book.packets[:witness["month"] - 1]:
        for order in packet.recorded:
            if order.qty is None or order.qty <= 0:
                continue
            before, after = depth_check(order, x - 1), depth_check(order, x)
            if before.expense is None or after.expense is None or before.expense == after.expense:
                continue
            changes.append(dict(
                date=order.execution, security_id=order.security_id, qty=order.qty,
                price_cents=order.price_cents, step_cents=before.step,
                before_k=before.capacity, after_k=after.capacity,
                before_last_cents=before.last_price, after_last_cents=after.last_price,
                expense_drop_micro=before.expense - after.expense,
            ))
    changes.sort(key=lambda row: (-row["expense_drop_micro"], row["date"], row["security_id"]))
    require(
        sum(row["expense_drop_micro"] for row in changes)
        == witness["tested_prior_buy_micro"] - witness["edge_prior_buy_micro"],
        "Разложение скачка не сошлось",
    )
    return dict(edge=edge, cash=witness, buy_changes=changes)


def analyze(books, frontiers, points, conflicts):
    combined = {name: [] for name in ("choice", "front", "constraints", "ties", "trades", "books")}
    for year, group in books.items():
        result = analyze_year(year, group, frontiers[year], points, conflicts.get(year))
        for name, acc in combined.items():
            value = result[name]
            acc.extend([value] if name == "choice" else value)
    combined["jump_example"] = jump_example(combined, books)
    return combined


def constraint_counts(rows):
    by_year = {}
    for year in sorted({row["year"] for row in rows}):
        counter = Counter(
            (row["move"], row["phase"], row["constraint"], row["model"])
            for row in rows if row["year"] == year
        )
        by_year[year] = [
            dict(move=move, phase=phase, constraint=rule, model=model, count=count)
            for (move, phase, rule, model), count in sorted(counter.items())
        ]
    return by_year
