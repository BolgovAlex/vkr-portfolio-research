"""Денежные стадии и точные условия равенства после условного выхода"""

from decimal import Decimal, localcontext
from fractions import Fraction


F = Fraction
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
BPS = (0, 10, 50, 100, 500)
FEES = (0, 3, 5, 10, 25, 50)
PARTS = ("nav_micro", "cash_micro", "sales_micro", "rights_micro", "stocks_micro")
CHECKS = ("gross_micro", "fee_micro", "net_micro", "value_micro")
MAIN_B, MAIN_F = 10, 3


class InputIssue(ValueError):
    def __init__(self, key, reason, status="STOP"):
        self.record = {"status": status, "key": str(key), "reason": reason}
        super().__init__(f"{status} {key} {reason}")


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise InputIssue(key, reason, status)


def _sum(*values):
    return sum(values) if all(v is not None for v in values) else None


def gap(left, right):
    return left - right if left is not None and right is not None else None


def sign(value):
    return "UNKNOWN" if value is None else "GT" if value > 0 else "LT" if value < 0 else "EQ"


def order_change(old, new):
    if "UNKNOWN" in (old, new):
        return "UNKNOWN"
    if old == new:
        return "SAME"
    if old == "EQ":
        return "TIE_RESOLVED"
    if new == "EQ":
        return "TIE_INTRODUCED"
    return "FLIP"


def _ratio_amount(part, full):
    return F(part) / full if part is not None and full is not None and full > 0 else None


def valuation(raw, b, f):
    """Оценка на заданных компонентах и ставках одного счета"""
    nav, cash, sales, rights, stocks = (raw.get(k) for k in PARTS)
    if any(v is not None and v < 0 for v in (sales, rights, stocks)):
        raise InputIssue("archive_components", "NEGATIVE_ARCHIVED_ASSET")
    components = _sum(cash, sales, rights, stocks)
    require(nav is None or components is None or nav == components,
            "archive_components", "ARCHIVED_NAV_IDENTITY_FAILURE")

    gross = None if stocks is None else stocks * F(10000 - b, 10000)
    fee = None if gross is None else gross * F(f, 10000)
    net = gap(gross, fee)
    on_sales = _sum(cash, sales, net)
    full_value = _sum(on_sales, rights)
    return {
        "cash_micro": cash, "after_sales_micro": on_sales, "value_micro": full_value, "rights_micro": rights,
        "nav_micro": nav, "sales_micro": sales, "stocks_micro": stocks,
        "gross_micro": gross, "fee_micro": fee, "net_micro": net, "exit_loss_micro": gap(stocks, net),
        "cash_share_of_value": _ratio_amount(cash, full_value),
        "archived_sales_share_of_value": _ratio_amount(sales, full_value),
        "exit_net_share_of_value": _ratio_amount(net, full_value),
        "rights_share_of_value": _ratio_amount(rights, full_value),
    }


def stages(key, raw, b, f):
    if raw is None:
        raw = {}
    detail = valuation(raw, b, f)
    for field in CHECKS:
        if raw.get(field) is not None and detail[field] is not None:
            require(raw[field] == detail[field], key, f"PREPARED_EXIT_MISMATCH/{field}")
    missing = [k for k in (*PARTS, "date") if raw.get(k) is None]
    return {
        **key, "b": b, "f": f,
        **{k: detail[k] for k in ("cash_micro", "after_sales_micro", "value_micro", "rights_micro")},
        "status": "UNKNOWN" if missing else "OK",
        "reason": "|".join(f"MISSING/{k}" for k in missing),
        "date": raw.get("date"),
        **{k: v for k, v in detail.items() if k not in ("cash_micro", "after_sales_micro", "value_micro", "rights_micro")},
        "actual_spendable_micro": None, "actual_spendable_status": "UNKNOWN",
    }


def value_log(left, right):
    if left is None or right is None or min(left, right) <= 0:
        return None, "UNKNOWN"
    ratio = F(left) / right
    with localcontext() as ctx:
        ctx.prec = max(60, len(str(ratio.numerator)) + len(str(ratio.denominator)) + 35)
        bp = (Decimal(ratio.numerator) / Decimal(ratio.denominator)).ln() * 10_000
    if ratio >= F(201, 200):
        flag = "AT_OR_ABOVE_POSITIVE"
    elif ratio <= F(200, 201):
        flag = "AT_OR_BELOW_NEGATIVE"
    else:
        flag = "BETWEEN"
    return bp, flag


def stage_order(key, left, right, b, f):
    mark, cash, sales, full = (
        gap(left[k], right[k]) for k in ("nav_micro", "cash_micro", "after_sales_micro", "value_micro")
    )
    ms, cs, ss, fs = (sign(v) for v in (mark, cash, sales, full))
    cash_to_sales, sales_to_full, mark_to_full = (
        order_change(a, c) for a, c in ((cs, ss), (ss, fs), (ms, fs))
    )
    if None not in (cash, sales, left["sales_micro"], right["sales_micro"], left["net_micro"], right["net_micro"]):
        require(sales - cash == left["sales_micro"] - right["sales_micro"] + left["net_micro"] - right["net_micro"],
                key, "SALES_STAGE_DIFFERENCE_FAILURE")
    rights = gap(left["rights_micro"], right["rights_micro"])
    if None not in (rights, sales, full):
        require(full == sales + rights, key, "RIGHTS_STAGE_DIFFERENCE_FAILURE")
    log_bp, effect = value_log(left["value_micro"], right["value_micro"])
    return {
        **key, "b": b, "f": f, "nav_gap_micro": mark, "cash_gap_micro": cash, "after_sales_gap_micro": sales,
        "value_gap_micro": full, "archived_sales_gap_micro": gap(left["sales_micro"], right["sales_micro"]),
        "exit_net_gap_micro": gap(left["net_micro"], right["net_micro"]), "rights_gap_micro": rights,
        "nav_sign": ms, "cash_sign": cs, "after_sales_sign": ss, "value_sign": fs,
        "cash_to_after_sales": cash_to_sales, "after_sales_to_value": sales_to_full, "nav_to_value": mark_to_full,
        "value_log_bp": log_bp, "value_effect": effect,
        "status": "UNKNOWN" if "UNKNOWN" in (ms, cs, ss, fs) else "OK",
        "reason": "|".join(k for k, result in (("MARK_INPUTS", ms), ("CASH_INPUTS", cs),
                                                ("SALES_INPUTS", ss), ("RIGHTS_INPUTS", fs))
                           if result == "UNKNOWN"),
    }


def affine_zero(base, rights):
    """Условие равенства на [0,1], включая обе границы"""
    if base is None or rights is None:
        return None, None, "UNKNOWN", None, None
    other = base + rights
    algebraic = -F(base) / rights if rights else None
    if algebraic is not None and 0 <= algebraic <= 1:
        state, root = "ROOT", algebraic
    elif base == rights == 0:
        state, root = "ALL", None
    else:
        state, root = "NONE", None
    return min(base, other), max(base, other), state, root, algebraic


def claim_row(key, left, right, stamp):
    base = gap(left["after_sales_micro"], right["after_sales_micro"])
    rights = gap(left["rights_micro"], right["rights_micro"])
    full = gap(left["value_micro"], right["value_micro"])
    if None not in (base, rights, full):
        require(full == base + rights, key, "MONTHLY_AFFINE_IDENTITY_FAILURE")
    lo, hi, status, root, algebraic = affine_zero(base, rights)
    return {
        **key, "low_micro": lo, "high_micro": hi, "status": status, "v": root,
        "date": stamp, "gap_v0_micro": base, "gap_v1_micro": full, "rights_gap_micro": rights,
        "max_full_assumption_error_micro": abs(rights) if rights is not None else None,
        "sign_v0": sign(base), "sign_v1": sign(full), "order_change": order_change(sign(base), sign(full)),
        "algebraic_v": algebraic,
        "left_after_sales_micro": left["after_sales_micro"], "right_after_sales_micro": right["after_sales_micro"],
        "left_rights_micro": left["rights_micro"], "right_rights_micro": right["rights_micro"],
        "zero_gap_v0": None if base is None else int(base == 0),
        "zero_rights_gap": None if rights is None else int(rights == 0),
        "both_rights_zero": None if rights is None else int(left["rights_micro"] == right["rights_micro"] == 0),
        "reason": ("MISSING_AFTER_SALES_OR_RIGHTS" if status == "UNKNOWN" else
                   "IDENTICAL_VALUES_FOR_ALL_V" if status == "ALL" else ""),
    }


def _order(books, v):
    evaluated = {}
    for model, stage in books.items():
        amount = stage["after_sales_micro"] + v * stage["rights_micro"]
        evaluated.setdefault(amount, []).append(model)
    groups = ["=".join(sorted(evaluated[v])) for v in sorted(evaluated, reverse=True)]
    return ">".join(groups), groups[0]


def common_orders(key, books, roots):
    """Проверка одновременно достижимого порядка трех книг на одном v"""
    if any(books[m]["after_sales_micro"] is None or books[m]["rights_micro"] is None for m in MODELS):
        return [{**key, "interval_type": "UNKNOWN", "v_lo": None, "v_hi": None,
                 "order": None, "leaders": None, "status": "UNKNOWN", "reason": "MISSING_BOOK_COMPONENT"}]
    cuts = sorted({F(0), F(1), *(r["v"] for r in roots if r["status"] == "ROOT")})
    output = []
    for i, v in enumerate(cuts):
        boundary_order, boundary_lead = _order(books, v)
        output.append({**key, "interval_type": "POINT", "v_lo": v, "v_hi": v,
                       "order": boundary_order, "leaders": boundary_lead, "status": "OK", "reason": ""})
        if i + 1 < len(cuts):
            end = cuts[i + 1]
            interior, lead = _order(books, (v + end) / 2)
            output.append({**key, "interval_type": "OPEN", "v_lo": v, "v_hi": end,
                           "order": interior, "leaders": lead, "status": "OK", "reason": ""})
    return output
