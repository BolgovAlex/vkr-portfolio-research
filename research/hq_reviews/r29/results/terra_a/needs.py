"""Зависимость действия от цены без заполнения неизвестных данных"""

from fractions import Fraction


class Stop(ValueError):
    def __init__(self, reason, *, key=None, action="price_need"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _quantity(value, *, nonnegative=False):
    if value is None:
        return None
    if isinstance(value, (bool, float)) or value == "":
        raise ValueError("missing or inexact quantity")
    number = Fraction(value)
    if number.denominator != 1 or (nonnegative and number < 0):
        raise ValueError("invalid quantity")
    return number.numerator


def price_need(phase, *, source_status, position=None, order=None, active=None, signal_needed=True, key=None):
    """Вернуть необходимость действия отдельно от исходного статуса цены"""
    context = dict(key or {})
    if phase not in ("SIGNAL", "EXECUTION", "VALUATION"):
        raise Stop("invalid phase", key=context)
    if source_status not in ("OK", "UNKNOWN", "STOP"):
        raise Stop("invalid source status", key=context)
    if active is not None and type(active) is not bool:
        raise Stop("invalid active flag", key=context)
    if signal_needed is not None and type(signal_needed) is not bool:
        raise Stop("invalid signal action", key=context)
    try:
        held = _quantity(position, nonnegative=True)
        pending = _quantity(order)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop("invalid position or order", key=context) from error
    status, reason = "UNKNOWN", "DEPENDENCY_UNKNOWN"
    if phase == "SIGNAL":
        if signal_needed is False:
            status, reason = "NOT_REQUIRED", "NO_SIGNAL_ACTION"
        elif signal_needed is True and active is True:
            status, reason = "REQUIRED", "ACTIVE_DECISION_MARK"
        elif signal_needed is True and active is False and held is not None:
            status, reason = (("REQUIRED", "INACTIVE_POSITIVE_EXIT_MARK") if held > 0 else
                              ("NOT_REQUIRED", "INACTIVE_ZERO_NO_ACTION"))
    elif phase == "EXECUTION":
        if pending is not None:
            status, reason = (("REQUIRED", "NONZERO_SUBMISSION") if pending else
                              ("NOT_REQUIRED", "NO_SUBMISSION"))
    else:
        if pending == 0 and held is not None:
            status, reason = (("REQUIRED", "POSITIVE_AFTER_TRADES") if held > 0 else
                              ("NOT_REQUIRED", "ZERO_NO_PENDING_ORDER"))
        elif pending is not None and pending != 0:
            reason = "PENDING_OUTCOME_UNKNOWN"
    return dict(phase=phase, source_status=source_status, action_status=status,
                reason=reason, rights_status="SEPARATE")
