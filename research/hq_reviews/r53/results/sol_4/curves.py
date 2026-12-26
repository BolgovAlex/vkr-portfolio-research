"""Ценовая чувствительность первого пакета на фиксированных количествах R53"""

from bisect import bisect_right
from fractions import Fraction
from math import ceil, floor

MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
INITIAL_MICRO = 100_000 * 1_000_000
MICRO_PER_CENT = 10_000
COST_PER_SHARE_CENT = 10_003
SCOPE = "PREFIX_R25_R33"

COST_FIELDS = (
    "model", "step_cents", "extra_micro", "net_micro", "remaining_cash_micro", "scope",
)
PAIR_FIELDS = ("pair", "step_cents", "extra_micro", "net_micro", "scope")
CROSSING_FIELDS = (
    "target_kind", "target", "zero_kind", "start_cents", "end_cents",
    "sign_before", "sign_after", "integer_before_step_cents", "integer_before_net_micro",
    "integer_after_step_cents", "integer_after_net_micro", "scope",
)
ISSUE_FIELDS = (
    "pair", "security_id", "symbol", "left_shares", "right_shares",
    "left_gap_cents", "right_gap_cents", "common_shares", "common_cancelled_cost_cap_micro",
    "base_net_difference_micro", "lower_net_change_micro", "upper_net_change_micro",
    "lower_step_cents", "upper_step_cents", "span_micro", "span_rank", "scope",
)
BOUND_FIELDS = (
    "pair", "base_net_micro", "lower_net_micro", "upper_net_micro",
    "uniform_lower_net_micro", "uniform_upper_net_micro", "common_shares",
    "common_cancelled_cost_cap_micro", "scope",
)


def _gap(purchase):
    return purchase["limit_cents"] - purchase["entry_cents"]


def _loss(purchase, step):
    return purchase["shares"] * COST_PER_SHARE_CENT * min(step, _gap(purchase))


def _ratio(value):
    return f"{value.numerator}/{value.denominator}"


def _zero_intervals(breaks, net):
    """На каждом участке результат аффинный, общие нулевые концы объединяются"""
    zeroes = [(Fraction(0), Fraction(0))] if net[0] == 0 else []
    for left, right in zip(breaks, breaks[1:]):
        left_net, right_net = net[left], net[right]
        if left_net == right_net == 0:
            interval = (Fraction(left), Fraction(right))
        elif left_net * right_net < 0:
            root = left + Fraction(left_net * (right - left), left_net - right_net)
            interval = (root, root)
        elif right_net == 0:
            interval = (Fraction(right), Fraction(right))
        else:
            continue
        if zeroes and zeroes[-1][1] == interval[0]:
            zeroes[-1] = (zeroes[-1][0], interval[1])
        else:
            zeroes.append(interval)
    return zeroes


def _interpolate(breaks, net, step):
    index = bisect_right(breaks, step) - 1
    left = breaks[index]
    if step == left:
        return net[left]
    right = breaks[index + 1]
    return net[left] + (net[right] - net[left]) * (step - left) / (right - left)


def _sign(value):
    return (value > 0) - (value < 0)


def _crossings(breaks, net, kind, label):
    zeroes = _zero_intervals(breaks, net)
    identity = {"target_kind": kind, "target": label, "scope": SCOPE}
    if not zeroes:
        return [{**identity, "zero_kind": "NO_ZERO"}]

    rows = []
    domain_end = breaks[-1]
    for index, (start, end) in enumerate(zeroes):
        previous_zero_end = zeroes[index - 1][1] if index else 0
        next_zero_start = zeroes[index + 1][0] if index + 1 < len(zeroes) else domain_end
        before = (
            _sign(_interpolate(breaks, net, (previous_zero_end + start) / 2))
            if previous_zero_end < start else ""
        )
        after = (
            _sign(_interpolate(breaks, net, (end + next_zero_start) / 2))
            if end < next_zero_start else ""
        )
        if start < end:
            event = "ZERO_INTERVAL"
        elif before == "" or after == "":
            event = "BOUNDARY"
        elif before == after:
            event = "TOUCH"
        else:
            event = "CROSS"
        integer_left = ceil(start) - 1
        integer_right = floor(end) + 1
        rows.append({
            **identity, "zero_kind": event, "start_cents": _ratio(start), "end_cents": _ratio(end),
            "sign_before": before, "sign_after": after,
            "integer_before_step_cents": integer_left if integer_left >= 0 else "",
            "integer_before_net_micro": net[integer_left] if integer_left >= 0 else "",
            "integer_after_step_cents": integer_right if integer_right <= domain_end else "",
            "integer_after_net_micro": net[integer_right] if integer_right <= domain_end else "",
        })
    return rows


def _issue_bounds(pair, left_book, right_book):
    """Разность по бумаге имеет изломы только на двух зазорах ее покупателей"""
    rows = []
    for security_id in left_book.keys() | right_book.keys():
        left = left_book.get(security_id)
        right = right_book.get(security_id)
        left_gap = _gap(left) if left is not None else 0
        right_gap = _gap(right) if right is not None else 0
        steps = {0, left_gap, right_gap}
        changes = {
            step: (_loss(right, step) if right is not None else 0)
            - (_loss(left, step) if left is not None else 0)
            for step in steps
        }
        lower_step = min(changes, key=lambda step: (changes[step], step))
        upper_step = min(changes, key=lambda step: (-changes[step], step))
        left_shares = left["shares"] if left is not None else 0
        right_shares = right["shares"] if right is not None else 0
        common_shares = min(left_shares, right_shares)
        common_cost = common_shares * COST_PER_SHARE_CENT * min(left_gap, right_gap)
        rows.append({
            "pair": pair, "security_id": security_id, "symbol": (left or right)["symbol"],
            "left_shares": left_shares, "right_shares": right_shares,
            "left_gap_cents": left_gap, "right_gap_cents": right_gap,
            "common_shares": common_shares, "common_cancelled_cost_cap_micro": common_cost,
            "base_net_difference_micro": (left["observed_net_micro"] if left is not None else 0)
            - (right["observed_net_micro"] if right is not None else 0),
            "lower_net_change_micro": changes[lower_step], "upper_net_change_micro": changes[upper_step],
            "lower_step_cents": lower_step, "upper_step_cents": upper_step,
            "span_micro": changes[upper_step] - changes[lower_step], "scope": SCOPE,
        })

    rows.sort(key=lambda row: (-row["span_micro"], row["security_id"]))
    for index, row in enumerate(rows, start=1):
        row["span_rank"] = index
    return rows


def analyze_curves(purchases):
    """Посчитать общую кривую и сепарабельные пределы без изменения количеств"""
    books = {model: {} for model in MODELS}
    for purchase in purchases:
        model, security_id = purchase["model"], purchase["security_id"]
        if model not in books or security_id in books[model]:
            raise ValueError(f"Недопустимый ключ покупки {model}/{security_id}")
        if purchase["shares"] <= 0 or purchase["entry_cents"] <= 0 or _gap(purchase) < 0:
            raise ValueError(f"Недопустимое количество или цена покупки {model}/{security_id}")
        books[model][security_id] = purchase

    breaks = sorted({0} | {_gap(purchase) for book in books.values() for purchase in book.values()})
    steps = range(breaks[-1] + 1)
    cost_rows, pair_rows, crossings, bounds, issue_bounds = [], [], [], [], []
    book_losses, book_net = {}, {}
    for model, book in books.items():
        base_net = sum(purchase["observed_net_micro"] for purchase in book.values())
        base_cash = INITIAL_MICRO - sum(
            purchase["shares"] * purchase["entry_cents"] * MICRO_PER_CENT + purchase["fee_micro"]
            for purchase in book.values()
        )
        losses = [sum(_loss(purchase, step) for purchase in book.values()) for step in steps]
        net = [base_net - loss for loss in losses]
        book_losses[model], book_net[model] = losses, net
        cost_rows.extend(
            {
                "model": model, "step_cents": step, "extra_micro": losses[step],
                "net_micro": net[step], "remaining_cash_micro": base_cash - losses[step], "scope": SCOPE,
            }
            for step in steps
        )
        crossings.extend(_crossings(breaks, net, "MODEL", model))

    for left, right in PAIRS:
        pair = f"{left}-{right}"
        net = [book_net[left][step] - book_net[right][step] for step in steps]
        pair_rows.extend(
            {
                "pair": pair, "step_cents": step, "extra_micro": book_losses[left][step] - book_losses[right][step],
                "net_micro": net[step], "scope": SCOPE,
            }
            for step in steps
        )
        crossings.extend(_crossings(breaks, net, "PAIR", pair))

        issues = _issue_bounds(pair, books[left], books[right])
        issue_bounds.extend(issues)
        bounds.append({
            "pair": pair, "base_net_micro": net[0],
            "lower_net_micro": net[0] + sum(row["lower_net_change_micro"] for row in issues),
            "upper_net_micro": net[0] + sum(row["upper_net_change_micro"] for row in issues),
            "uniform_lower_net_micro": min(net), "uniform_upper_net_micro": max(net),
            "common_shares": sum(row["common_shares"] for row in issues),
            "common_cancelled_cost_cap_micro": sum(row["common_cancelled_cost_cap_micro"] for row in issues),
            "scope": SCOPE,
        })

    return {
        "cost.csv": (COST_FIELDS, cost_rows),
        "pair_cost.csv": (PAIR_FIELDS, pair_rows),
        "crossings.csv": (CROSSING_FIELDS, crossings),
        "independent_bounds.csv": (BOUND_FIELDS, bounds),
        "pair_issue_bounds.csv": (ISSUE_FIELDS, issue_bounds),
    }
