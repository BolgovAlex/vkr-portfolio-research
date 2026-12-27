"""Движение от сигнала до закрытия в попарном разрезе"""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from itertools import accumulate
from typing import Iterator


PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEES = (3, 10)
SCOPE = "PREFIX_R25_R33"
MICRO_PER_CENT = 10_000


@dataclass(frozen=True)
class Leg:
    shares: int
    movement_per_share_micro: int
    symbol: str
    signal: str


MISSING_LEG = Leg(0, 0, "", "")


def index_trades(trades):
    indexed: dict[str, dict[tuple[str, str], Leg]] = defaultdict(dict)
    for row in trades:
        model = row["model"]
        key = (row["execution"], row["security_id"])
        shares = row["signed_qty"]
        if key in indexed[model] or shares == 0:
            raise ValueError(f"Дублированная или нулевая сделка: {model}, {key}")
        indexed[model][key] = Leg(
            shares, MICRO_PER_CENT * (row["price_cents"] - row["mark_cents"]),
            row["symbol"], row["signal"],
        )
    return indexed


def pair_keys(left, right) -> Iterator[dict]:
    for execution, issue in sorted(left.keys() | right.keys()):
        key = execution, issue
        a, b = left.get(key, MISSING_LEG), right.get(key, MISSING_LEG)
        if a.shares and b.shares and (a.symbol, a.signal) != (b.symbol, b.signal):
            raise ValueError(f"Не совпадают тикер или дата сигнала: {key}")

        common_shares = 0
        if a.shares * b.shares > 0:
            category = "SAME_DIRECTION"
            common_shares = min(abs(a.shares), abs(b.shares))
        elif a.shares and b.shares:
            category = "OPPOSITE_DIRECTION"
        else:
            category = "LEFT_ONLY" if a.shares else "RIGHT_ONLY"
        signed_common = common_shares if a.shares >= 0 else -common_shares
        a_rest, b_rest = a.shares - signed_common, b.shares - signed_common
        a_common = signed_common * a.movement_per_share_micro
        b_common = signed_common * b.movement_per_share_micro
        a_rest_move = a_rest * a.movement_per_share_micro
        b_rest_move = b_rest * b.movement_per_share_micro
        yield {
            "signal": a.signal or b.signal, "execution": execution, "security_id": issue,
            "symbol": a.symbol or b.symbol, "category": category,
            "left_signed_qty": a.shares, "right_signed_qty": b.shares,
            "common_qty": common_shares, "common_signed_qty": signed_common,
            "left_residual_signed_qty": a_rest, "right_residual_signed_qty": b_rest,
            "left_common_movement_micro": a_common, "right_common_movement_micro": b_common,
            "common_movement_micro": a_common - b_common,
            "left_residual_movement_micro": a_rest_move, "right_residual_movement_micro": b_rest_move,
            "residual_movement_micro": a_rest_move - b_rest_move,
            "movement_micro": a_common - b_common + a_rest_move - b_rest_move,
        }


def issue_rows(keys) -> Iterator[dict]:
    by_issue: dict[str, list[dict]] = defaultdict(list)
    for row in keys:
        by_issue[row["security_id"]].append(row)
    for issue, rows in sorted(by_issue.items()):
        moves = [row["movement_micro"] for row in rows]
        positive = sum(move for move in moves if move > 0)
        negative = sum(move for move in moves if move < 0)
        yield {
            "security_id": issue, "symbol": rows[0]["symbol"], "date_count": len(rows),
            "positive_dates_micro": positive, "negative_dates_micro": negative,
            "cross_date_cancel_micro": min(positive, -negative),
            "common_movement_micro": sum(row["common_movement_micro"] for row in rows),
            "residual_movement_micro": sum(row["residual_movement_micro"] for row in rows),
            "movement_micro": positive + negative,
        }


def coverage(issues, net):
    direction = (net > 0) - (net < 0)
    ranked = sorted(
        (row for row in issues if direction * row["movement_micro"] > 0),
        key=lambda row: (-direction * row["movement_micro"], row["security_id"]),
    )
    cumulative = list(accumulate(direction * row["movement_micro"] for row in ranked))
    if direction:
        size = bisect_left(cumulative, abs(net)) + 1
        previous = cumulative[size - 2] if size > 1 else 0
        covered = cumulative[size - 1]
    else:
        size, previous, covered = 0, None, 0
    ranks = {
        row["security_id"]: (rank, total)
        for rank, (row, total) in enumerate(zip(ranked, cumulative, strict=True), 1)
    }
    return {
        "direction": direction,
        "cover_min_issues": size,
        "cover_prev_abs_micro": previous, "cover_abs_micro": covered,
        "cover_symbols": "|".join(row["symbol"] for row in ranked[:size]),
    }, ranks


def pair_summary(keys, issues, cover):
    total = sum(row["movement_micro"] for row in issues)
    positive_keys = sum(max(0, row["movement_micro"]) for row in keys)
    negative_keys = sum(min(0, row["movement_micro"]) for row in keys)
    positive_issues = sum(max(0, row["movement_micro"]) for row in issues)
    negative_issues = sum(min(0, row["movement_micro"]) for row in issues)
    direction = cover["direction"]
    if direction > 0:
        same_issues, opposite_issues, opposite_keys = positive_issues, -negative_issues, -negative_keys
    elif direction < 0:
        same_issues, opposite_issues, opposite_keys = -negative_issues, positive_issues, positive_keys
    else:
        same_issues = opposite_issues = opposite_keys = None
    categories = {}
    for kind in ("SAME_DIRECTION", "OPPOSITE_DIRECTION", "LEFT_ONLY", "RIGHT_ONLY"):
        group = [row for row in keys if row["category"] == kind]
        categories[f"{kind.lower()}_keys"] = len(group)
        categories[f"{kind.lower()}_movement_micro"] = sum(row["movement_micro"] for row in group)
    return {
        "key_count": len(keys), "issue_count": len(issues),
        "movement_micro": total,
        "common_movement_micro": sum(row["common_movement_micro"] for row in keys),
        "residual_movement_micro": sum(row["residual_movement_micro"] for row in keys),
        "positive_keys_micro": positive_keys, "negative_keys_micro": negative_keys,
        "positive_issues_micro": positive_issues, "negative_issues_micro": negative_issues,
        "cross_date_cancel_micro": sum(row["cross_date_cancel_micro"] for row in issues),
        "same_direction_issue_abs_micro": same_issues,
        "opposing_issue_abs_micro": opposite_issues, "opposing_key_abs_micro": opposite_keys,
        **categories, **cover,
    }


def pair_tables(trades, statuses):
    """Формирует итог, ключи по датам и свидетелей покрытия по выпускам"""
    indexed = index_trades(trades)
    summaries, detail, issues_out = [], [], []
    for left, right in PAIRS:
        keys = list(pair_keys(indexed[left], indexed[right]))
        issues = list(issue_rows(keys))
        cover, ranks = coverage(issues, sum(row["movement_micro"] for row in issues))
        summary = pair_summary(keys, issues, cover)
        for fee in FEES:
            states = {statuses[model, fee] for model in (left, right)}
            if states - {"FIXED", "PRO_FORMA"}:
                raise ValueError(f"Неизвестный статус пары: {left}-{right}, {fee}")
            context = {
                "scope": SCOPE, "fee_bp": fee, "mode": "MARK", "pair": f"{left}-{right}",
                "status": "PRO_FORMA" if "PRO_FORMA" in states else "FIXED",
            }
            summaries.append({**context, **summary})
            detail.extend({**context, **row} for row in keys)
            for row in issues:
                rank, prefix = ranks.get(row["security_id"], (None, None))
                issues_out.append({
                    **context, **row, "cover_rank": rank, "cover_prefix_abs_micro": prefix,
                    "in_min_cover": int(rank is not None and rank <= cover["cover_min_issues"]),
                })
    return {
        "pair_timing.csv": summaries, "pair_keys.csv": detail, "pair_issues.csv": issues_out,
    }
