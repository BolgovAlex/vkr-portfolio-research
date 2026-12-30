"""Сигнальная опора и диагностическое сравнение на следующем закрытии"""

from fractions import Fraction
from math import ceil, floor

from api import within
from inputs import integer, price


VARIANTS = ("old_1", "old_2", "main", "cta_first")


def geometry(sent, limit, close):
    passed = within(sent, limit, close)
    if passed is None:
        return dict(within=None, slack_usd=None, slack_bp=None, touch_usd=None, touch_bp=None,
                    flip_at_touch=None, cent_flip_price=None, cent_flip_usd=None, cent_flip_bp=None)
    side = 1 if sent > 0 else -1
    slack = side * (limit - close)
    basis = 10000 / close
    edge = floor(100 * limit) if sent > 0 else ceil(100 * limit)
    flip_cents = edge + side if passed else edge
    flip = Fraction(flip_cents, 100) if flip_cents > 0 else None
    flip_distance = abs(close - flip) if flip is not None else None
    return dict(
        within=passed, slack_usd=slack, slack_bp=slack * basis, touch_usd=abs(slack),
        touch_bp=abs(slack * basis), flip_at_touch=not passed, cent_flip_price=flip,
        cent_flip_usd=flip_distance, cent_flip_bp=basis * flip_distance if flip_distance is not None else None,
    )


def signal_limit(sent, mark):
    """Лимит по записанному правилу со знаком стороны и округлением центов"""
    cents = floor(105 * mark) if sent > 0 else ceil(95 * mark)
    return Fraction(cents, 100)


def _covered(row):
    return row is not None and row["paths"] != "0"


def _known_unit(row):
    if not _covered(row) or row["first_unknown"] or not row["segment_start"]:
        return False
    return price(row, "after", blank=True) is not None and price(row, "split", blank=True) is not None


def _signal_support(order, support):
    if support is None:
        return None, "OUTSIDE_WITHOUT_SUPPORT"
    if integer(support, "qty") != order.sent or Fraction(integer(support, "limit_cents", 1), 100) != order.limit:
        raise ValueError(f"STOP: сигнальная опора относится к другой подаче {order.support_key}")
    if support["status"] != "CONDITIONAL" or integer(support, "rows", 0) != 1:
        return None, "SUPPORT_UNCONFIRMED"
    if support["reason"] != "OK" or not 1 <= integer(support, "ordinal") <= 16:
        return None, "SUPPORT_UNCONFIRMED"
    if support["mark_cents"] == "":
        return None, "SUPPORT_MARK_UNKNOWN"
    mark = Fraction(integer(support, "mark_cents", 1), 100)
    if (support["compatibility"] == "MATCH") != (signal_limit(order.sent, mark) == order.limit):
        raise ValueError(f"STOP: расходится проверка округления опоры {order.support_key}")
    return mark, ""


def signal_evidence(order, row, support):
    if _covered(row):
        if support is not None:
            raise ValueError(f"STOP: опора вне разрешенной сигнальной фазы {order.support_key}")
        source = "S04"
        mark = price(row, "main", blank=True) if _known_unit(row) else None
        reason = "SIGNAL_MARK_OR_UNIT_UNKNOWN" if mark is None else ""
    else:
        source = "SIGNAL_SUPPORT" if support is not None else "OUTSIDE"
        mark, reason = _signal_support(order, support)
    computed = signal_limit(order.sent, mark) if mark is not None else None
    return dict(
        signal_source=source, signal_paths=int(row["paths"]), signal_mark=mark, signal_limit=computed,
        signal_match=None if computed is None else computed == order.limit,
        signal_reason=reason,
    )


def _execution_basis(signal_row, execution_row):
    if not _covered(execution_row):
        return "EXECUTION_OUTSIDE"
    if not _known_unit(execution_row) or price(execution_row, "split") != 1:
        return "EXECUTION_UNIT_UNKNOWN"
    if _covered(signal_row):
        if not _known_unit(signal_row) or signal_row["segment_start"] != execution_row["segment_start"]:
            return "SIGNAL_TO_EXECUTION_UNIT_UNKNOWN"
        if price(signal_row, "after") != price(execution_row, "after"):
            return "SIGNAL_TO_EXECUTION_UNIT_UNKNOWN"
    return "OK"


def execution_evidence(order, signal_row, execution_row):
    unit = _execution_basis(signal_row, execution_row)
    paths = int(execution_row["paths"]) if execution_row is not None else 0
    marks, conditions = {}, {}
    for mode in VARIANTS:
        applies = (mode != "old_1" or paths >= 1) and (mode != "old_2" or paths == 2)
        mark = price(execution_row, mode, blank=True) if applies and paths else None
        marks[mode + "_close"] = mark if applies else ""
        conditions[mode + "_within"] = (
            within(order.sent, order.limit, mark if unit == "OK" else None) if applies else ""
        )
    observed = {c for c in conditions.values() if type(c) is bool}
    unavailable = tuple(mode for mode in VARIANTS if conditions[mode + "_within"] is None)
    return dict(
        execution_paths=paths if execution_row is not None else None,
        execution_reason=execution_row["reason"] if execution_row is not None else "CALENDAR_UNKNOWN",
        execution_unit=unit, **marks, **conditions, observed_switch=len(observed) == 2,
        unknown_variants=unavailable,
    )
