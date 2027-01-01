"""Баланс отдельного подтвержденного или видимого исполнения R23"""

from collections import Counter
from fractions import Fraction

from r186 import feed


_BP = 10_000
_FEE = Fraction(3, _BP)
_SIDES = {"BUY": 1, "SELL": -1}
_DELAYS = (0, 100, 1000)


def _require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def _usd(r, key):
    value = r.get(key)
    _require(type(value) in (Fraction, int), f"денежное поле {key}")
    return Fraction(value)


def _count(r, key):
    value = r.get(key)
    _require(type(value) is int and value >= 0, f"целое поле {key}")
    return value


def _check_scope(r, requested, lo, hi):
    status, scope = r.get("status"), r.get("scope")
    _require(0 <= lo <= hi <= requested and requested > 0, "границы исполнения")
    if status == "UNKNOWN":
        _require(scope == "VISIBLE_ONLY" and r.get("reason") == "DEPTH" and lo < hi, "видимая часть")
    else:
        expected = "REJECT" if lo == 0 else "FULL" if lo == requested else "PARTIAL"
        _require(scope == "COMPLETE" and lo == hi and status == expected, "статус исполнения")


def _bp(amount, base):
    return str(amount * _BP / base) if base else None


def _sign(x):
    return int(x > 0) - int(x < 0)


def account(r):
    """Восстановить счет по отметке прихода и сверить связь с расходом от сигнала"""
    _require(type(r) is dict, "строка случая")
    case_id = r.get("case_id")
    _require(isinstance(case_id, str) and case_id, "ключ случая")
    side = r.get("side")
    _require(isinstance(side, str) and side in _SIDES, "сторона заявки")
    delay = _count(r, "delay_ms")
    _require(delay in _DELAYS, "задержка")
    d = _SIDES[side]
    q, hi = _count(r, "q_lo"), _count(r, "q_hi")
    _check_scope(r, _count(r, "shares"), q, hi)
    m0, ma = _usd(r, "signal_mid_usd"), _usd(r, "arrival_mid_usd")
    _require(m0 > 0 and ma > 0, "середина котировок")
    if q:
        v = _usd(r, "vwap_usd")
        _require(v > 0, "средняя цена сделки")
        gross = q * v
    else:
        _require("vwap_usd" in r and r["vwap_usd"] is None, "цена при отказе")
        gross = Fraction(0)
    fee = _FEE * gross
    settled, reserve = _usd(r, "initial_settled_usd"), _usd(r, "initial_reserved_usd")
    _require(0 <= reserve <= settled, "резерв покупки")
    if side == "BUY":
        spent = gross + fee
        _require(spent <= reserve, "покупка сверх резерва")
        available, pending, released = settled - spent, Fraction(0), reserve - spent
    else:
        _require(reserve == 0, "резерв при продаже")
        available, pending, released = settled, gross - fee, Fraction(0)

    start_shares = _count(r, "initial_shares")
    end_shares = start_shares + d * q
    _require(end_shares >= 0 and end_shares == _count(r, "final_shares"), "остаток акций")
    start_nav = settled + start_shares * ma
    end_nav = available + pending + end_shares * ma
    change = end_nav - start_nav
    movement = d * q * (ma - m0)
    pre_fee = d * (gross - q * m0)
    total = pre_fee + fee
    residual = total + change - movement
    _require(residual == 0, "невязка расхода и счета")

    expected = {
        "initial_nav_usd": start_nav, "final_nav_usd": end_nav, "nav_change_usd": change,
        "final_settled_usd": available, "final_unsettled_usd": pending, "released_reserve_usd": released,
        "gross_usd": gross, "fee_usd": fee, "movement_usd": movement, "pre_fee_usd": pre_fee, "total_usd": total,
    }
    for field, value in expected.items():
        _require(_usd(r, field) == value, f"сверка {field}")

    base = q * m0
    economic = -total
    amounts = {
        "start_nav_usd": start_nav, "end_nav_usd": end_nav, "nav_change_usd": change,
        "available_usd": available, "pending_usd": pending, "released_reserve_usd": released,
        "movement_usd": movement, "total_usd": total, "signal_outcome_usd": economic,
        "residual_usd": residual,
    }
    return {
        "case_id": case_id, "status": r["status"], "scope": r["scope"],
        "side": side, "delay_ms": delay,
        "q_lo": q, "q_hi": hi, "start_shares": start_shares, "end_shares": end_shares,
        **{key: str(value) for key, value in amounts.items()},
        "signal_base_usd": str(base) if base else None,
        "nav_change_bp": _bp(change, base),
        "signal_outcome_bp": _bp(economic, base),
        "gap_bp": _bp(movement, base),
        "nav_sign": _sign(change) if base else None,
        "signal_outcome_sign": _sign(economic) if base else None,
        "opposite": change * economic < 0 if base else None,
    }


def _frequency(rows):
    n = len(rows)
    opposite = sum(r["opposite"] for r in rows)
    zero_one = sum((r["nav_sign"] == 0) != (r["signal_outcome_sign"] == 0) for r in rows)
    zero_both = sum(r["nav_sign"] == r["signal_outcome_sign"] == 0 for r in rows)
    return {
        "denominator": n,
        "opposite": opposite,
        "same_nonzero": n - opposite - zero_one - zero_both,
        "zero_on_one_side": zero_one,
        "zero_on_both_sides": zero_both,
        "opposite_pct": str(Fraction(100 * opposite, n)) if n else None,
        "status": "COUNTED" if n else "NO_DENOMINATOR",
    }


def _strongest(rows):
    return min(rows, key=lambda r: (-abs(Fraction(r["gap_bp"])), r["case_id"]), default=None)


def _sale_example(exact):
    sells = [r for r in exact if r["side"] == "SELL"]
    row = min(
        sells, key=lambda r: (-Fraction(r["pending_usd"]), r["case_id"]), default=None,
    )
    if row is None:
        return {"status": "NO_EXACT_SALE", "case": None}
    available, pending = Fraction(row["available_usd"]), Fraction(row["pending_usd"])
    return {
        "status": "COMPLETE", "case": row,
        "premature_available_usd": str(available + pending),
        "overstatement_usd": str(pending),
    }


def study():
    rows = feed.cases()
    accounts = [account(r) for r in rows]
    _require(len({r["case_id"] for r in accounts}) == len(accounts), "повтор случая")
    exact = [r for r in accounts if r["scope"] == "COMPLETE" and r["q_lo"] > 0]
    visible = [r for r in accounts if r["scope"] == "VISIBLE_ONLY"]
    disagreements = [r for r in exact if r["opposite"]]
    largest_gap = _strongest(exact)
    largest_opposite_gap = _strongest(disagreements)
    return {
        "cases_checked": len(accounts),
        "status_counts": dict(sorted(Counter(r["status"] for r in accounts).items())),
        "residual_usd_max_abs": "0" if accounts else None,
        "exact": {
            "overall": _frequency(exact),
            "by_side": {side: _frequency([r for r in exact if r["side"] == side]) for side in _SIDES},
            "by_delay_ms": {
                str(delay): _frequency([r for r in exact if r["delay_ms"] == delay])
                for delay in _DELAYS
            },
            "by_side_delay_ms": {
                side: {
                    str(delay): _frequency([
                        r for r in exact if r["side"] == side and r["delay_ms"] == delay
                    ])
                    for delay in _DELAYS
                }
                for side in _SIDES
            },
        },
        "visible_only": {
            "cases": len(visible),
            "status": "UNKNOWN",
            "example": next(iter(visible), None),
        },
        "largest_gap": {"status": "COUNTED" if largest_gap else "NO_DENOMINATOR", "case": largest_gap},
        "largest_opposite_gap": {
            "status": "COUNTED" if largest_opposite_gap else "NO_OPPOSITE",
            "case": largest_opposite_gap,
        },
        "pending_sale_example": _sale_example(exact),
    }
