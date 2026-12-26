"""Издержки пар на общих и остаточных количествах"""

from collections import defaultdict
from fractions import Fraction
from typing import NamedTuple


PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEE_BPS = (0, 3, 5, 10, 25, 50)
SCOPE = "PREFIX_R25_R33"
MICRO_PER_CENT = 10_000
QUANTITY_FIELDS = ("common_shares", "left_residual_shares", "right_residual_shares")
COHORTS = ("left_common", "right_common", "left_residual", "right_residual")
MONEY_FIELDS = ("turnover_micro", "movement_micro")
AMOUNT_FIELDS = QUANTITY_FIELDS + tuple(
    f"{cohort}_{field}" for cohort in COHORTS for field in MONEY_FIELDS
)


class Terms(NamedTuple):
    size: int
    price_cents: int
    movement_micro_per_share: int


ABSENT = Terms(0, 0, 0)


def index_terms(trades):
    by_model = defaultdict(dict)
    seen = set()
    for row in trades:
        model = row["model"]
        key = (row["execution"], row["security_id"])
        if (model, *key) in seen:
            raise ValueError(f"Повтор сделки {(model, *key)}")
        seen.add((model, *key))
        quantity = row["signed_qty"]
        if not quantity:
            raise ValueError(f"Нулевое количество по сделке {(model, *key)}")
        side = "BUY" if quantity > 0 else "SELL"
        sign = 1 if quantity > 0 else -1
        price_cents = row["price_cents"]
        movement_micro = sign * (price_cents - row["mark_cents"]) * MICRO_PER_CENT
        by_model[model][(*key, side)] = Terms(abs(quantity), price_cents, movement_micro)
    return by_model


def pair_keys(pair, left_trades, right_trades):
    for execution, security_id, side in sorted(left_trades.keys() | right_trades.keys()):
        key = execution, security_id, side
        left = left_trades.get(key, ABSENT)
        right = right_trades.get(key, ABSENT)
        common = min(left.size, right.size)
        left_residual = left.size - common
        right_residual = right.size - common
        row = {
            "scope": SCOPE,
            "pair": pair,
            "execution": execution,
            "security_id": security_id,
            "side": side,
            "common_shares": common,
            "left_residual_shares": left_residual,
            "right_residual_shares": right_residual,
        }
        portions = ((left, common), (right, common), (left, left_residual), (right, right_residual))
        for cohort, (terms, shares) in zip(COHORTS, portions, strict=True):
            row[f"{cohort}_turnover_micro"] = shares * terms.price_cents * MICRO_PER_CENT
            row[f"{cohort}_movement_micro"] = shares * terms.movement_micro_per_share
        yield row


def summarize_keys(rows):
    slices = defaultdict(list)
    slices["PREFIX", "", "", ""] = []
    for row in rows:
        execution = row["execution"]
        side = row["side"]
        for slice_key in (
            ("PREFIX", "", "", ""),
            ("DATE", execution, "", ""),
            ("SIDE", "", "", side),
            ("DATE_SIDE", execution, "", side),
            ("ISSUE", execution, row["security_id"], ""),
        ):
            slices[slice_key].append(row)
    for (dimension, execution, security_id, side), keys in slices.items():
        context = {
            "dimension": dimension,
            "execution": execution,
            "security_id": security_id,
            "side": side,
        }
        yield context, {field: sum(row[field] for row in keys) for field in AMOUNT_FIELDS}


def differences(amounts):
    result = {}
    for cohort in ("common", "residual"):
        for field in MONEY_FIELDS:
            result[f"{cohort}_{field}"] = (
                amounts[f"left_{cohort}_{field}"] - amounts[f"right_{cohort}_{field}"]
            )
    return result


def fee_row(context, amounts, deltas, fee_bp, status):
    row = {**context, "fee_bp": fee_bp, "status": status}
    row.update({field: amounts[field] for field in QUANTITY_FIELDS})
    for cohort in ("common", "residual"):
        turnover = deltas[f"{cohort}_turnover_micro"]
        movement = deltas[f"{cohort}_movement_micro"]
        fee = fee_bp * (turnover // MICRO_PER_CENT)
        row[f"{cohort}_turnover_diff_micro"] = turnover
        row[f"{cohort}_movement_diff_micro"] = movement
        row[f"{cohort}_fee_diff_micro"] = fee
        row[f"{cohort}_total_diff_micro"] = movement + fee
    for field in ("turnover", "movement", "fee", "total"):
        suffix = f"{field}_diff_micro"
        row[suffix] = row[f"common_{suffix}"] + row[f"residual_{suffix}"]
    return row


def interval_root(intercept, slope):
    if slope == 0:
        return ("NO_ROOT_IN_RANGE" if intercept else "IDENTICAL"), None
    root = Fraction(-intercept, slope)
    lower, upper = FEE_BPS[0], FEE_BPS[-1]
    if lower < root < upper:
        return "CROSSING", root
    if root in (lower, upper):
        return "ENDPOINT", root
    return "NO_ROOT_IN_RANGE", None


def pair_status(statuses, models, fee_bp):
    model_statuses = {statuses[model, fee_bp] for model in models}
    return "PRO_FORMA" if "PRO_FORMA" in model_statuses else "FIXED"


def sign(value):
    return (value > 0) - (value < 0)


def analyze_pairs(trades, statuses):
    """Таблицы ключей, парных разностей и точных корней по префиксу"""
    by_model = index_terms(trades)
    detail, grid, roots = [], [], []
    for models in PAIRS:
        left, right = models
        pair = f"{left}-{right}"
        keys = list(pair_keys(pair, by_model[left], by_model[right]))
        detail.extend(keys)
        grid_status = {fee: pair_status(statuses, models, fee) for fee in FEE_BPS}
        for context, amounts in summarize_keys(keys):
            context = {"scope": SCOPE, "pair": pair, **context}
            deltas = differences(amounts)
            intercept = deltas["common_movement_micro"] + deltas["residual_movement_micro"]
            turnover = deltas["common_turnover_micro"] + deltas["residual_turnover_micro"]
            slope = turnover // MICRO_PER_CENT
            kind, root = interval_root(intercept, slope)
            upper = intercept + FEE_BPS[-1] * slope
            roots.append({
                **context,
                "movement_diff_micro": intercept,
                "fee_diff_micro_per_bp": slope,
                "total_diff_at_0_micro": intercept,
                "total_diff_at_50_micro": upper,
                "sign_0": sign(intercept),
                "sign_50": sign(upper),
                "status_at_0": grid_status[0],
                "status_at_50": grid_status[50],
                "root_kind": kind,
                "root_fee_bp": root if root is not None else "",
                "status_at_root": pair_status(statuses, models, root) if root is not None else "",
            })
            if context["dimension"] != "ISSUE":
                for fee_bp, status in grid_status.items():
                    grid.append(fee_row(context, amounts, deltas, fee_bp, status))
    return {"pair_cost_keys.csv": detail, "pair_costs.csv": grid, "pair_cost_roots.csv": roots}
