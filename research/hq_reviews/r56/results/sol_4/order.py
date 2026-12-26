"""Точные границы порядка книг по условной стоимости выхода"""

from dataclasses import dataclass
from itertools import accumulate, pairwise


RATE_GRID = (0, 3, 5, 10, 25, 50)
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
SCOPE = "PREFIX_R25_R33"
VALUATION = "CONDITIONAL_EXIT_VALUATION"


@dataclass(frozen=True)
class DepthInterval:
    first: int
    last: int
    left_beyond_at_first: int
    right_beyond_at_first: int
    left_active_issues: int
    right_active_issues: int

    def beyond_difference(self, depth):
        left = self.left_beyond_at_first - self.left_active_issues * (depth - self.first)
        right = self.right_beyond_at_first - self.right_active_issues * (depth - self.first)
        return left - right


def depth_intervals(left_book, right_book, max_depth):
    """На каждом интервале число активных выпусков постоянно"""
    left, right = tuple(left_book.values()), tuple(right_book.values())
    cuts = sorted({0, max_depth + 1, *left, *right})
    for first, following in pairwise(cuts):
        left_active = [qty - first for qty in left if qty > first]
        right_active = [qty - first for qty in right if qty > first]
        yield DepthInterval(first, following - 1, sum(left_active), sum(right_active),
                            len(left_active), len(right_active))


def first_thresholds(start_gap, approach, k_max):
    """Два целых порога при заданной скорости сближения в миллионных USD за цент"""
    if start_gap == 0 or approach <= 0:
        return None, None
    whole_steps, remainder = divmod(abs(start_gap), approach)
    first_destroy = whole_steps + int(remainder != 0)
    first_reverse = whole_steps + 1
    return (first_destroy if first_destroy <= k_max else None,
            first_reverse if first_reverse <= k_max else None)


def first_witness(by_depth, column):
    candidates = []
    for depth, thresholds in by_depth.items():
        step = thresholds[column]
        if step is not None:
            candidates.append((step, depth))
    return min(candidates, default=None)


def largest_prefixes(books, count):
    """Суммы крупнейших остатков для Q(d) = max_j (S(j) - j*d)"""
    sums = {}
    for model, positions in books.items():
        ranked = sorted(positions.values(), reverse=True)
        sums[model] = list(accumulate(ranked + [0] * (count - len(ranked))))
    return [
        {"j": j, "h_sum_top_shares": h, "m_sum_top_shares": m, "b_sum_top_shares": b,
         "h_minus_m_shares": h - m, "m_minus_b_shares": m - b,
         "scope": SCOPE, "valuation": VALUATION}
        for j, (h, m, b) in enumerate(zip(sums["H"], sums["M"], sums["B"], strict=True), 1)
    ]


def order_tables(books, marks, states):
    """Результаты по парам и проверяемые границы по всем целым глубинам"""
    max_depth = max((qty for book in books.values() for qty in book.values()), default=0)
    k_max = min(marks.values())
    nominal = {model: sum(marks[key] * qty for key, qty in book.items())
               for model, book in books.items()}
    intervals_out, summary, witnesses = [], [], []

    for left, right in PAIRS:
        spans = list(depth_intervals(books[left], books[right], max_depth))
        differences = {depth: span.beyond_difference(depth) for span in spans
                       for depth in range(span.first, span.last + 1)}
        for fee in RATE_GRID:
            multiplier = 10_000 - fee
            lhs, rhs = states[left, fee], states[right, fee]
            gap = (lhs["cash_micro"] + lhs["rights_micro"] - rhs["cash_micro"] - rhs["rights_micro"]
                   + multiplier * (nominal[left] - nominal[right]))
            sign = (gap > 0) - (gap < 0)
            step = {depth: sign * multiplier * diff for depth, diff in differences.items()}
            limits = {depth: first_thresholds(gap, approach, k_max)
                      for depth, approach in step.items()}
            max_approach_depth = max(step, key=step.__getitem__)
            destroy = first_witness(limits, 0)
            reverse = first_witness(limits, 1)
            destroy_k, destroy_d = destroy if destroy is not None else (None, None)
            reverse_k, reverse_d = reverse if reverse is not None else (None, None)

            context = {
                "pair": f"{left}-{right}", "fee_bp": fee,
                "status": "PRO_FORMA" if "PRO_FORMA" in (lhs["status"], rhs["status"]) else "FIXED",
                "scope": SCOPE, "valuation": VALUATION,
                "k_max": k_max, "baseline_gap_micro": gap, "baseline_sign": sign,
            }
            summary.append({
                **context,
                "d_max": max_depth,
                "max_approach_micro_per_cent": step[max_approach_depth],
                "max_approach_d": max_approach_depth,
                "worst_oriented_gap_at_cap_micro": (
                    abs(gap) - step[max_approach_depth] * k_max if sign else None),
                "depths_with_destroy": sum(x[0] is not None for x in limits.values()),
                "depths_with_reverse": sum(x[1] is not None for x in limits.values()),
                "first_destroy_k": destroy_k, "first_destroy_d": destroy_d,
                "first_reverse_k": reverse_k, "first_reverse_d": reverse_d,
                "range_result": (
                    "INITIAL_TIE" if sign == 0 else
                    "REVERSAL_REACHABLE" if reverse_k is not None else
                    "TIE_REACHABLE" if destroy_k is not None else "STRICT_ORDER_PRESERVED"
                ),
            })

            for span in spans:
                local = [limits[d] for d in range(span.first, span.last + 1)]
                intervals_out.append({
                    **context,
                    "d_first": span.first, "d_last": span.last,
                    "left_beyond_at_d_first": span.left_beyond_at_first,
                    "right_beyond_at_d_first": span.right_beyond_at_first,
                    "left_active_issues": span.left_active_issues,
                    "right_active_issues": span.right_active_issues,
                    "approach_at_d_first_micro_per_cent": step[span.first],
                    "approach_change_per_depth_micro_per_cent": (
                        sign * multiplier * (span.right_active_issues - span.left_active_issues)),
                    "depths_with_destroy": sum(x[0] is not None for x in local),
                    "depths_with_reverse": sum(x[1] is not None for x in local),
                })

            cases = [("K_MAX_D0", 0, k_max)]
            if sign:
                cases.append(("K_MAX_WORST_MARGIN", max_approach_depth, k_max))
            if destroy is not None:
                k, depth = destroy
                cases.append(("FIRST_DESTRUCTION", depth, k))
            if reverse is not None:
                k, depth = reverse
                cases.append(("FIRST_REVERSAL", depth, k))
            for kind, depth, k in cases:
                delta = multiplier * differences[depth]
                previous = k - 1 if k > 0 else None
                witnesses.append({
                    **context, "kind": kind, "d": depth,
                    "k_previous": previous, "gap_previous_micro": (
                        gap - delta * previous if previous is not None else None),
                    "k": k, "gap_micro": gap - delta * k,
                })

    return {
        "ranking_summary.csv": summary,
        "ranking_intervals.csv": intervals_out,
        "ranking_witnesses.csv": witnesses,
        "ranking_share_prefixes.csv": largest_prefixes(books, len(marks)),
    }
