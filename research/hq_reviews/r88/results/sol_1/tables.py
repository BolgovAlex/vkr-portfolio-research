"""Контрактные таблицы и проверяемые примеры по отдельным датам"""

from collections import Counter
from fractions import Fraction
from itertools import combinations, product
from math import ceil

from inputs import KEY
from limits import (BP, LIMIT_MULTIPLIER, UNKNOWN, Day, Issue, Model, Scan,
                    quantity_bound, snapshot)


DAY_KEY = KEY[:3]
PAIRED_DATE = "2021-12-09"
COMPARISON_FIELDS = ("initial", "both_known", "both_unknown", "one_unknown", "neither_breached",
                     "only_first_breached", "only_second_breached", "both_breached", "same_breaching_issues",
                     "both_issues_breached_in_both", "different_limit_answer")


def decimal(value: Fraction | int | None, *, upper: bool = False) -> str:
    if value is None:
        return ""
    scaled = Fraction(value) * 1_000_000
    digits = ceil(scaled) if upper else round(scaled)
    whole, rest = divmod(abs(digits), 1_000_000)
    return f"{'-' if digits < 0 else ''}{whole}.{rest:06d}"


def ru(value: Fraction | int, *, upper: bool = False) -> str:
    return decimal(value, upper=upper).replace(".", ",")


def limits_rows(days: list[Day]):
    for day in days:
        for result in day.methods:
            reasons = "|".join(f"{row.issue.symbol}/{row.reason}" for row in result.model.marks if row.reason)
            known = result.known
            yield (*day.key, result.model.method, len(day.grid), known, result.breaches, len(day.grid) - known,
                   decimal(result.excess_bp(), upper=True), decimal(result.excess_usd(), upper=True),
                   str(result.excess_bp()), str(result.excess_usd()), result.both_breached,
                   result.old_only, result.new_only, reasons)


def issue_quotes(days: list[Day]):
    for day in days:
        for i, issue in enumerate(day.issues):
            for result in day.methods:
                model = result.model
                mark = model.marks[i]
                cap = issue.initial_max
                best = result.max_share[i]
                share_bp = Fraction(BP * best.marked.stocks[i], best.marked.nav)
                yield (*issue.key, model.method, issue.symbol, decimal(issue.previous_cents),
                       decimal(model.cents(mark.price) if mark.price is not None else None),
                       decimal(issue.model_rate_usd), issue.rates_basis, issue.identity, issue.price_status_r86, cap,
                       decimal(share_bp, upper=True), str(share_bp), int(best.marked.stocks[i] > 0),
                       "UNKNOWN" if mark.reason else "OK", mark.reason)


def make_threshold_inputs(day: Day, index: int):
    domain = [range(1) if i == index else range(issue.initial_max + 1) for i, issue in enumerate(day.issues)]
    return product(*domain)


def neighbor(model: Model, index: int, others: tuple[int, ...], quantity: int | None) -> str:
    if quantity is None:
        return "UNKNOWN"
    if not 0 <= quantity <= model.marks[index].issue.initial_max:
        return "OUTSIDE_INITIAL_RANGE"
    changed = (*others[:index], quantity, *others[index + 1:])
    marked = snapshot(model, changed)
    if marked is None:
        return "UNKNOWN"
    return "BREACH" if marked.current_mask & (1 << index) else "OK"


def threshold_rows(days: list[Day]):
    for day in days:
        for i, issue in enumerate(day.issues):
            remaining = tuple(other for j, other in enumerate(day.issues) if j != i)
            for result in day.methods:
                model = result.model
                for others in make_threshold_inputs(day, i):
                    bound = quantity_bound(model, i, others)
                    coeff, rhs, rhs_without = bound.coefficient, bound.rhs, bound.rhs_without_other_right
                    maximum = bound.maximum
                    margin = rhs - coeff * maximum if rhs is not None and coeff is not None and maximum is not None else None
                    yield (*issue.key, model.method, issue.symbol, "|".join(other.key[3] for other in remaining),
                           sum(others), issue.initial_max,
                           decimal(model.cents(coeff) if coeff is not None else None),
                           decimal(model.cents(rhs) if rhs is not None else None),
                           decimal(model.cents(rhs_without) if rhs_without is not None else None),
                           bound.raw_max, bound.raw_without_other_right, maximum, bound.without_other_right,
                           decimal(model.cents(margin) if margin is not None else None), int(bound.zero_known),
                           neighbor(model, i, others, maximum - 1 if maximum is not None else None),
                           neighbor(model, i, others, maximum),
                           neighbor(model, i, others, maximum + 1 if maximum is not None else None),
                           "OK" if maximum is not None else "UNKNOWN", bound.reason)


def compare(first: Scan, second: Scan) -> Counter[tuple[int, int]]:
    return Counter(zip(first.states, second.states, strict=True))


def comparison_counts(states: Counter[tuple[int, int]]) -> dict[str, int]:
    totals: dict[str, int] = {field: 0 for field in COMPARISON_FIELDS}
    for (a, b), count in states.items():
        totals["initial"] += count
        if a == UNKNOWN or b == UNKNOWN:
            totals["both_unknown" if a == b else "one_unknown"] += count
            continue
        totals["both_known"] += count
        if a and b:
            totals["both_breached"] += count
            totals["same_breaching_issues"] += count if a == b else 0
            totals["both_issues_breached_in_both"] += count if (a & b).bit_count() == 2 else 0
        elif a or b:
            totals["only_first_breached" if a else "only_second_breached"] += count
            totals["different_limit_answer"] += count
        else:
            totals["neither_breached"] += count
    return totals


def method_pairs(days: list[Day]):
    for day in days:
        for first, second in combinations(day.methods, 2):
            stats = comparison_counts(compare(first, second))
            yield (*day.key, first.model.method, second.model.method, *(stats[field] for field in COMPARISON_FIELDS))


def state_label(mask: int, issues: tuple[Issue, ...]) -> str:
    if mask == UNKNOWN:
        return "UNKNOWN"
    return "|".join(issue.symbol for i, issue in enumerate(issues) if mask & (1 << i)) or "NONE"


def paired_states(days: list[Day]):
    day = next(item for item in days if item.key[2] == PAIRED_DATE)
    labels = sorted((state_label(mask, day.issues), mask) for mask in (*range(1 << len(day.issues)), UNKNOWN))
    for first, second in combinations(day.methods, 2):
        counts = compare(first, second)
        for (start, a), (end, b) in product(labels, repeat=2):
            yield (*day.key, first.model.method, second.model.method, start, end, counts[a, b])


def witness_rows(days: list[Day]):
    rows = []
    for day in days:
        for result in day.methods:
            model = result.model
            samples = [("MAX_EXCESS_BP", "", result.max_bp), ("MAX_EXCESS_USD", "", result.max_usd)]
            samples.extend(("MAX_SHARE", issue.key[3], example)
                           for issue, example in zip(day.issues, result.max_share, strict=True))
            if result.denominator_example is not None:
                samples.append(("OLD_VS_NEW", "", result.denominator_example))
            for sample, target, example in samples:
                marked = example.marked
                for i, issue in enumerate(day.issues):
                    stock, right = marked.stocks[i], marked.rights[i]
                    excess = Fraction(max(0, LIMIT_MULTIPLIER * stock - marked.nav), LIMIT_MULTIPLIER)
                    rows.append((*issue.key, model.method, sample, target, issue.symbol, example.quantities[i],
                                 decimal(model.usd(marked.cash)), decimal(model.usd(stock)), decimal(model.usd(right)),
                                 decimal(model.usd(marked.nav)), decimal(Fraction(stock * BP, marked.nav)),
                                 decimal(Fraction(stock * BP, model.start)),
                                 decimal(excess / (100 * model.scale), upper=True),
                                 int(bool(marked.current_mask & (1 << i))), int(bool(marked.old_mask & (1 << i)))))
    return sorted(rows, key=lambda row: row[:7])


def all_tables(days: list[Day]):
    return (
        ("limits", (*DAY_KEY, "method", "initial", "known", "breached", "unknown", "max_excess_bp", "max_excess_usd",
                    "max_excess_bp_exact", "max_excess_usd_exact", "both_breached", "old_nav_only", "new_nav_only",
                    "unknown_reason"), limits_rows(days)),
        ("quotes", (*KEY, "method", "symbol", "prev_cents", "mark_cents", "model_rate_usd", "basis", "identity",
                    "price_status_r86", "initial_max", "max_share_bp", "max_share_bp_exact", "positive_known",
                    "status", "reason"), issue_quotes(days)),
        ("thresholds", (*KEY, "method", "symbol", "other_security_id", "other_quantity", "initial_max",
                        "coefficient_cents", "rhs_cents", "rhs_without_other_right_cents", "raw_max",
                        "raw_max_without_other_right", "max_quantity", "max_without_other_right",
                        "margin_at_max_cents", "zero_known", "below_max_status", "at_max_status", "above_max_status",
                        "status", "reason"), threshold_rows(days)),
        ("method_pairs", (*DAY_KEY, "method_first", "method_second", *COMPARISON_FIELDS), method_pairs(days)),
        ("paired_states", (*DAY_KEY, "method_first", "method_second", "state_first", "state_second", "count"),
         paired_states(days)),
        ("witnesses", (*KEY, "method", "example", "target_security_id", "symbol", "quantity", "cash_usd",
                       "stock_usd", "right_usd", "nav_usd", "share_bp", "share_old_nav_bp", "excess_usd",
                       "breached", "breached_old_nav"), witness_rows(days)),
    )
