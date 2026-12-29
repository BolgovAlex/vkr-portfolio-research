"""Воспроизводимые вызовы и точные ступени одного учебного кандидата"""

import csv
from fractions import Fraction

from markowitz import CAP, FEE, MARKS_CENTS, MARKS_MICRO, NEUTRAL_VARIANCE, target, target_at_risk


NAV = 100_000_000_000
EXAMPLE_OLD = (0, 500)
EXAMPLE_CODES = "UN"
RISK_MIN, RISK_MAX = 1, 20


def staircase():
    scale = FEE * Fraction(NAV, MARKS_MICRO[1]) / NEUTRAL_VARIANCE
    capped_qty = min(EXAMPLE_OLD[1], (CAP * NAV) // MARKS_MICRO[1])
    final_qty = target_at_risk(NAV, EXAMPLE_OLD, EXAMPLE_CODES, RISK_MAX)[1]
    quantity_a = target(NAV, EXAMPLE_OLD, EXAMPLE_CODES)[0]
    result = []
    for quantity in range(capped_qty, final_qty-1, -1):
        left = Fraction(RISK_MIN) if quantity == capped_qty else scale / (quantity+1)
        right = min(Fraction(RISK_MAX), scale / quantity)
        result.append(dict(
            risk_left=left, risk_right=right, left_included=int(quantity == capped_qty), right_included=1,
            quantity_a=quantity_a, quantity_b=quantity,
        ))
    return result


def examples(path):
    with path.open(encoding="utf-8", newline="") as stream:
        samples = {
            row["month"]: row for row in csv.DictReader(stream)
            if row["month"] in {"1997-01", "1997-02", "1997-03"}
        }
    requests = [("TABLE_SIGNAL", month, NAV, (0, 0), row["h"]) for month, row in sorted(samples.items())]
    for row in samples.values():
        if (int(row["mark_a"]), int(row["mark_b"])) != MARKS_CENTS:
            raise ValueError("STOP: отметки учебного сигнала не совпали с контрактом")
    requests.extend([
        ("N_HOLD_BOUNDARY", None, NAV, (750, 375), "NN"),
        ("N_ABOVE_HOLD", None, NAV, (751, 376), "NN"),
        ("OVER_CAP", None, NAV, (1500, 1000), "NU"),
        ("ONE_LOT_EXACT", None, 100_000_000, (0, 0), "UU"),
        ("ONE_MICRO_BELOW", None, 99_999_999, (0, 0), "UU"),
        ("NEUTRAL_LOT_EQUAL", None, 400_000_000, (3, 0), "ND"),
        ("NEUTRAL_LOT_BELOW", None, 399_999_999, (3, 0), "ND"),
    ])
    result = []
    for name, month, nav, old, codes in requests:
        a, b = target(nav, old, codes)
        result.append(dict(case=name, month=month, nav_micro=nav, old_a=old[0], old_b=old[1],
                           codes=codes, target_a=a, target_b=b))
    return result
