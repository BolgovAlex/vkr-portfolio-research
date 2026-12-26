"""Парное разложение издержек на общий объем и остатки книг"""

from fractions import Fraction

from .inputs import PAIRS, PERIODS, SCOPE


AMOUNT_FIELDS = (
    "left_shortfall_micro",
    "right_shortfall_micro",
    "common_price_delta_micro",
    "common_commission_delta_micro",
    "common_shortfall_delta_micro",
    "left_remainder_price_micro",
    "left_remainder_commission_micro",
    "right_remainder_price_micro",
    "right_remainder_commission_micro",
    "remainder_shortfall_delta_micro",
    "shortfall_delta_micro",
)
DETAIL_FIELDS = (
    "pair", "period", "signal", "execution", "step", "security_id",
    "left_signed_qty", "right_signed_qty", "common_side", "common_qty",
    "left_remainder_qty", "right_remainder_qty",
    "left_mark_cents", "right_mark_cents", "left_price_cents", "right_price_cents",
    *AMOUNT_FIELDS, "abs_rank_whole", "abs_rank_period", "scope",
)
SUMMARY_FIELDS = (
    "pair", "period", "execution_keys", "common_keys", "common_qty",
    "left_remainder_qty", "right_remainder_qty", *AMOUNT_FIELDS, "scope",
)


def _group_trades(shortfalls):
    by_key = {}
    models = {model for pair in PAIRS for model in pair}
    start, end = PERIODS["WHOLE"]
    for row in shortfalls:
        key = row["execution"], row["security_id"]
        model = row["model"]
        group = by_key.setdefault(key, {})
        if model not in models or model in group:
            raise ValueError(f"Недопустимый ключ парного разложения {model} {key}")
        step, quantity = row["step"], row["signed_qty"]
        if not (type(step) is int and start < step <= end and type(quantity) is int and quantity != 0):
            raise ValueError(f"Недопустимый шаг или количество {model} {key}")
        if row["total_shortfall_micro"] != row["price_move_micro"] + row["commission_micro"]:
            raise ValueError(f"Не сходятся компоненты издержек {model} {key}")
        if group:
            previous = next(iter(group.values()))
            if row["signal"] != previous["signal"] or step != previous["step"]:
                raise ValueError(f"Разные сигнал или шаг на общем ключе {key}")
        group[model] = row
    return by_key


def _split_amounts(trade, common_qty):
    """Разнести движение и комиссию пропорционально исполненным акциям"""
    if trade is None:
        return 0, 0, 0, 0
    share = Fraction(common_qty, abs(trade["signed_qty"]))
    move = trade["price_move_micro"]
    fee = trade["commission_micro"]
    common_move = share * move
    common_fee = share * fee
    return common_move, common_fee, move - common_move, fee - common_fee


def _paired_row(pair, group):
    left_model, right_model = pair
    left = group.get(left_model, {})
    right = group.get(right_model, {})
    source = left or right
    left_qty, right_qty = left.get("signed_qty", 0), right.get("signed_qty", 0)
    common_qty = min(abs(left_qty), abs(right_qty)) if left_qty * right_qty > 0 else 0
    left_common_move, left_common_fee, left_remaining_move, left_remaining_fee = _split_amounts(left or None, common_qty)
    right_common_move, right_common_fee, right_remaining_move, right_remaining_fee = _split_amounts(right or None, common_qty)
    common_move_delta = left_common_move - right_common_move
    common_fee_delta = left_common_fee - right_common_fee
    common_delta = common_move_delta + common_fee_delta
    remainder_delta = (left_remaining_move + left_remaining_fee) - (right_remaining_move + right_remaining_fee)
    left_total = left.get("total_shortfall_micro", 0)
    right_total = right.get("total_shortfall_micro", 0)
    total_delta = left_total - right_total
    if total_delta != common_delta + remainder_delta:
        raise ValueError(f"Не сходится разложение {pair} {source['execution']} {source['security_id']}")
    return {
        "pair": "-".join(pair),
        "period": "JAN" if source["step"] <= PERIODS["JAN"][1] else "FEB",
        "signal": source["signal"],
        "execution": source["execution"],
        "step": source["step"],
        "security_id": source["security_id"],
        "left_signed_qty": left_qty,
        "right_signed_qty": right_qty,
        "common_side": ("BUY" if left_qty > 0 else "SELL") if common_qty else "",
        "common_qty": common_qty,
        "left_remainder_qty": abs(left_qty) - common_qty,
        "right_remainder_qty": abs(right_qty) - common_qty,
        "left_mark_cents": left.get("mark_cents", ""),
        "right_mark_cents": right.get("mark_cents", ""),
        "left_price_cents": left.get("price_cents", ""),
        "right_price_cents": right.get("price_cents", ""),
        "left_shortfall_micro": left_total,
        "right_shortfall_micro": right_total,
        "common_price_delta_micro": common_move_delta,
        "common_commission_delta_micro": common_fee_delta,
        "common_shortfall_delta_micro": common_delta,
        "left_remainder_price_micro": left_remaining_move,
        "left_remainder_commission_micro": left_remaining_fee,
        "right_remainder_price_micro": right_remaining_move,
        "right_remainder_commission_micro": right_remaining_fee,
        "remainder_shortfall_delta_micro": remainder_delta,
        "shortfall_delta_micro": total_delta,
        "scope": SCOPE,
    }


def _rank(rows, field):
    order = sorted(rows, key=lambda row: (-abs(row["shortfall_delta_micro"]), row["execution"], row["security_id"]))
    for rank, row in enumerate(order, 1):
        row[field] = rank


def _summary(pair, period, rows):
    fields = ("common_qty", "left_remainder_qty", "right_remainder_qty", *AMOUNT_FIELDS)
    return {
        "pair": "-".join(pair),
        "period": period,
        "execution_keys": len(rows),
        "common_keys": sum(row["common_qty"] > 0 for row in rows),
        **{field: sum(row[field] for row in rows) for field in fields},
        "scope": SCOPE,
    }


def _encode(rows):
    output = []
    for row in rows:
        normalized = {}
        for key, value in row.items():
            if isinstance(value, Fraction):
                value = value.numerator if value.denominator == 1 else str(value)
            normalized[key] = value
        output.append(normalized)
    return output


def analyze_pairs(shortfalls):
    """Вернуть разность затрат левой и правой книги на совпавших и остаточных акциях"""
    grouped = _group_trades(shortfalls)
    details = []
    summary = []
    for pair in PAIRS:
        rows = [_paired_row(pair, group) for _, group in sorted(grouped.items()) if any(book in group for book in pair)]
        for period, (start, end) in PERIODS.items():
            portion = [row for row in rows if start < row["step"] <= end]
            _rank(portion, "abs_rank_whole" if period == "WHOLE" else "abs_rank_period")
            summary.append(_summary(pair, period, portion))
        details.extend(rows)
    return {
        "pair_costs.csv": (DETAIL_FIELDS, _encode(details)),
        "pair_cost_summary.csv": (SUMMARY_FIELDS, _encode(summary)),
    }
