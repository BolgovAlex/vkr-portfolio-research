"""Требования отдельных заявок и сравнение только внутри границы штаба"""

from fractions import Fraction

from r99_sol4_inputs import MODELS, Issue, Order, check, iso, whole
from r99_sol4_math import BP, Thresholds


def limits(key: tuple[str, str], order: Order, threshold: Thresholds | None) -> dict:
    ladder = order.ladder
    return {
        "year": key[0], "model": key[1], "signal": order.signal, "security_id": order.security,
        "status": "OK" if threshold is not None else "UNKNOWN",
        "worst_usd": threshold.worst if threshold is not None else None,
        "average_usd": threshold.average if threshold is not None else None,
        "first_usd": threshold.first if threshold is not None else None,
        "execution": order.execution, "side": order.side, "submitted": order.submitted,
        "recorded_shares": ladder.units if ladder is not None else None,
        "price_cents": ladder.close if ladder is not None else None, "limit_cents": order.limit,
        "step_cents": ladder.tick if ladder is not None else None, "reason": "" if ladder is not None else "NO_OWN_EXECUTION_RECORD",
    }


def misleading(row: dict, order: Order, threshold: Thresholds) -> dict:
    ladder = order.ladder
    assert ladder is not None
    outcome = ladder.average_witness(threshold.average)
    check(int(outcome["last_cents"]) > 0 and Fraction(outcome["limit_breach_bp"]) > 0
          and Fraction(outcome["average_bp"]) <= Fraction(outcome["limit_bp"]), "AVERAGE_WITNESS_CONFLICT")
    return {**row, "depth_gap_usd": threshold.worst - threshold.average, **outcome,
            "short_at_average": ladder.units - outcome["covered_at_average"]}


def maxima(rows: list[dict], witnesses: list[dict], years: tuple[str, ...]) -> list[dict]:
    summary = []
    for year in years:
        for side in ("BUY", "SELL"):
            valid = [r for r in rows if (r["year"], r.get("side"), r["status"]) == (year, side, "OK")]
            errors = [r for r in witnesses if (r["year"], r["side"]) == (year, side)]
            missing = sum((r["year"], r.get("side"), r["status"]) == (year, side, "UNKNOWN") for r in rows)
            summary.append({
                "year": year, "side": side, "status": "OK" if valid else "UNKNOWN",
                "recorded": len(valid), "missing": missing, "average_false_pass": len(errors),
                "max_worst_usd": max((r["worst_usd"] for r in valid), default=None),
                "max_average_usd": max((r["average_usd"] for r in valid), default=None),
                "max_first_usd": max((r["first_usd"] for r in valid), default=None),
                "max_depth_gap_usd": max((r["depth_gap_usd"] for r in errors), default=0 if valid else None),
            })
    return summary


def validate_book(key: tuple[str, str], orders: list[Order], base: dict) -> int:
    year, _ = key
    check(iso(base, "start") == f"{int(year)-1}-12-31" and iso(base, "end") == f"{year}-12-31",
          "YEAR_BOUNDARY_CONFLICT")
    expected = whole(base, "submitted")
    if len(orders) < expected:
        raise Issue("UNKNOWN", "MISSING_ORDER_ROWS")
    identities = {(o.execution, o.security) for o in orders}
    signals = {(o.signal, o.execution) for o in orders}
    check(len(identities) == len(orders) and len(signals) == len({s for s, _ in signals}) == len({d for _, d in signals}),
          "DUPLICATE_ISSUE_OR_PACKET_CONFLICT")
    check(len(orders) == expected and sum(o.ladder is not None for o in orders) == whole(base, "recorded"),
          "ANNUAL_ORDER_COUNTS_CONFLICT")
    return whole(base, "nav_micro")


def cross_prices(books: dict[tuple[str, str], list[Order]]) -> dict[str, Issue]:
    seen, conflicts = {}, {}
    for (year, model), rows in books.items():
        for o in rows:
            if o.ladder is None:
                continue
            key = year, o.execution, o.security
            previous = seen.setdefault(key, (o.ladder.close, model))
            if previous[0] != o.ladder.close:
                conflicts[year] = Issue("STOP", f"CLOSE_CONFLICT/{o.execution}/{o.security}/{previous[1]}-{model}")
    return conflicts


def depth_row(meta: dict, model: str, side: str, depth: int | None, orders: list[Order],
              issue: Issue | None = None) -> dict:
    """Суммирует расходы только по заявкам, обеспеченным целиком"""

    base = {**meta, "model": model, "side": side, "depth_usd": depth}
    if issue is not None:
        return {**base, "status": issue.status, "reason": issue.reason}
    selected = [o.ladder for o in orders if o.side == side and o.ladder is not None]
    missing = sum(o.side == side and o.ladder is None for o in orders)
    counts = {"recorded": len(selected), "missing": missing}
    if depth is None:
        return {**base, **counts, "status": "UNKNOWN", "reason": "MISSING_SIDE_DEPTH"}
    full = partial = blocked = multi = covered = wanted = 0
    full_shares = full_nominal = price = fee = 0
    for ladder in selected:
        a = ladder.at(depth)
        wanted += ladder.units
        covered += a.covered
        if a.total_micro is None:
            partial += a.covered > 0
            blocked += a.covered == 0
            continue
        assert a.full_levels is not None and a.price_micro is not None and a.fee_delta_micro is not None
        full += 1
        multi += a.full_levels > 1
        full_shares += ladder.units
        full_nominal += ladder.nominal_micro
        price += a.price_micro
        fee += a.fee_delta_micro
    # Если известных заявок нет, это отсутствие измерения, а не доказанная достаточность
    status = "FAIL" if covered < wanted else "PASS" if selected else "UNKNOWN"
    reason = "INSUFFICIENT_AT_LIMIT" if status == "FAIL" else "" if selected else "NO_RECORDED_ORDERS"
    return {
        **base, **counts, "multi": multi, "full": full, "partial": partial, "blocked": blocked,
        "short_shares": wanted - covered, "recorded_shares": wanted, "covered_shares": covered,
        "full_order_shares": full_shares, "partially_covered_shares": covered - full_shares,
        "full_nominal_micro": full_nominal,
        "full_price_micro": price if full else None, "full_fee_delta_micro": fee if full else None,
        "full_extra_micro": price + fee if full else None,
        "realized_price_bp": str(Fraction(BP * price, full_nominal)) if full_nominal else "",
        "expense_status": "KNOWN_ON_FULL_SUBSET" if full else "UNKNOWN",
        "expense_reason": "" if full else "NO_FULL_ORDERS",
        "status": status, "reason": reason,
    }


def annual_point(meta: dict, depths: list[dict], nav: dict[tuple[str, str], int], issue: Issue | None) -> dict:
    year = meta["year"]
    if issue is not None:
        return {**meta, "status": issue.status, "reason": issue.reason}
    if meta["frontier_status"] != "PASS":
        return {**meta, "status": meta["frontier_status"], "reason": meta["frontier_reason"]}
    if any(row["status"] == "FAIL" for row in depths):
        return {**meta, "status": "STOP", "reason": "PASS_FRONTIER_CONFLICTS_WITH_PRICE_LIMIT"}
    if any(row["status"] != "PASS" for row in depths) or any((year, m) not in nav for m in MODELS):
        return {**meta, "status": "UNKNOWN", "reason": "INCOMPLETE_COMPARABLE_YEAR"}
    costs = {m: sum(r["full_extra_micro"] for r in depths if r["model"] == m) for m in MODELS}
    values = {m: nav[year, m] - costs[m] for m in MODELS}
    ranks = ["=".join(m for m in MODELS if values[m] == level) for level in sorted(set(values.values()), reverse=True)]
    return {
        **meta, "status": "PASS", "reason": "", "ranking": ">".join(ranks), "leaders": ranks[0],
        **{f"{m.lower()}_nav_micro": values[m] for m in MODELS}, **{f"{m.lower()}_extra_micro": costs[m] for m in MODELS},
        "bm_diff_micro": values["B"] - values["M"], "bh_diff_micro": values["B"] - values["H"],
        "hm_diff_micro": values["H"] - values["M"],
    }
