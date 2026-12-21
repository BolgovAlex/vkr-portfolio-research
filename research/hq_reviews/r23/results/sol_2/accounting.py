"""Точный проход IOC и проверка независимого счета."""
from dataclasses import dataclass
from fractions import Fraction


TICK = 10_000
FEE_RATE = Fraction(3, 10_000)
ZERO = Fraction(0)
KNOWN = {"FULL", "PARTIAL", "REJECT"}


@dataclass(frozen=True)
class Fill:
    status: str
    visible_shares: int | None
    unfilled_visible: int | None
    gross_usd: Fraction | None
    fee_usd: Fraction | None
    vwap_usd: Fraction | None
    reason: str = ""


@dataclass(frozen=True)
class Opening:
    shares: int
    settled: Fraction | None
    reserved: Fraction | None
    mark: Fraction | None
    nav: Fraction | None


@dataclass(frozen=True)
class Closing:
    shares: int
    settled: Fraction
    unsettled: Fraction
    released: Fraction
    nav: Fraction
    change: Fraction
    mark_effect: Fraction
    fee: Fraction


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def direction(side):
    require(side in ("BUY", "SELL"), "invalid_side")
    return 1 if side == "BUY" else -1


def unavailable(reason):
    return Fill("UNKNOWN", None, None, None, None, None, reason)


def sweep(side, requested, limit, levels):
    """Вернуть видимый исход и оставшуюся встречную сторону для искусственной последовательности."""
    d = direction(side)
    require(requested > 0 and limit >= 0 and levels, "unproved_order_or_depth")
    missing, gross_ticks, remaining = requested, 0, []
    limit_stopped = False
    for i, (price, available) in enumerate(levels):
        if d * (price - limit) > 0:
            limit_stopped = True
            remaining.extend(levels[i:])
            break
        traded = min(missing, available)
        missing -= traded
        gross_ticks += traded * price
        if not missing:
            if traded < available:
                remaining.append((price, available - traded))
            remaining.extend(levels[i + 1:])
            break
    visible = requested - missing
    if not missing:
        status = "FULL"
    elif not visible:
        status = "REJECT"
    elif limit_stopped or levels[-1][0] == limit:
        status = "PARTIAL"
    else:
        status = "UNKNOWN"
    gross = Fraction(gross_ticks, TICK)
    outcome = Fill(status, visible, missing, gross, gross * FEE_RATE,
                   gross / visible if visible else None, "DEPTH" if status == "UNKNOWN" else "")
    return outcome, tuple(remaining)


def open_account(order, signal_available, mark):
    buy = direction(order.side) == 1
    shares = 0 if buy else order.shares
    if buy:
        settled = (Fraction(order.shares * order.limit_1e4, TICK) * (1 + FEE_RATE)
                   if signal_available and order.limit_1e4 is not None else None)
        reserved = settled
    else:
        settled = reserved = ZERO
    nav = None
    if settled is not None and (not shares or mark is not None):
        nav = settled + (shares * mark if shares else ZERO)
    return Opening(shares, settled, reserved, mark, nav)


def monetary_fill(order, fill):
    q, gross, fee = fill.visible_shares, fill.gross_usd, fill.fee_usd
    require(q is not None and gross is not None and fill.unfilled_visible is not None, "missing_visible_cash_flow")
    require(fee is not None, "missing_commission")
    require(0 <= q <= order.shares and fill.unfilled_visible == order.shares - q, "share_balance_mismatch")
    require(gross > 0 if q else gross == 0, "gross_balance_mismatch")
    require(fee == FEE_RATE * gross, "commission_mismatch")
    require(fill.vwap_usd == (gross / q if q else None), "vwap_balance_mismatch")
    return q, gross, fee


def marked(opening, shares, settled, unsettled):
    return settled + unsettled + shares * opening.mark


def validate_ledger(order, fill, opening, closing):
    """Связать факт проводки с резервом, расчетной очередью и независимым мостом NAV."""
    q, gross, fee = monetary_fill(order, fill)
    d = direction(order.side)
    require(opening.mark is not None and opening.mark > 0 and
            opening.settled is not None and opening.reserved is not None and opening.nav is not None,
            "missing_initial_valuation")
    require(opening == open_account(order, True, opening.mark), "opening_balance_mismatch")
    require(closing.shares == opening.shares + d * q, "position_balance_mismatch")
    require(closing.fee == fee, "fee_posting_mismatch")
    if d == 1:
        require(closing.unsettled == 0, "purchase_unsettled_mismatch")
        require(closing.released >= 0 and closing.released + gross + fee == opening.reserved,
                "reserve_release_mismatch")
        require(closing.settled == closing.released, "purchase_cash_mismatch")
    else:
        require(closing.settled == 0 and closing.released == 0, "premature_sale_cash")
        require(closing.unsettled == gross - fee, "sale_unsettled_mismatch")
    require(closing.nav == marked(opening, closing.shares, closing.settled, closing.unsettled), "nav_components_mismatch")
    effect = -d * (gross - q * opening.mark)
    require(closing.mark_effect == effect and closing.change == closing.nav - opening.nav == effect - fee,
            "nav_bridge_mismatch")


def settle(order, fill, opening):
    q, gross, fee = monetary_fill(order, fill)
    require(opening.mark is not None and opening.settled is not None and
            opening.reserved is not None and opening.nav is not None, "missing_initial_valuation")
    buy = direction(order.side) == 1
    if buy:
        shares = q
        settled = released = opening.reserved - gross - fee
        unsettled = ZERO
    else:
        shares = order.shares - q
        settled = released = ZERO
        unsettled = gross - fee
    nav = marked(opening, shares, settled, unsettled)
    effect = (q * opening.mark - gross) if buy else (gross - q * opening.mark)
    closing = Closing(shares, settled, unsettled, released, nav, nav - opening.nav, effect, fee)
    validate_ledger(order, fill, opening, closing)
    return closing


def exact_text(value):
    if value is None:
        return ""
    if not isinstance(value, Fraction):
        return str(value)
    rest, places = value.denominator, []
    for prime in (2, 5):
        count = 0
        while rest % prime == 0:
            rest //= prime
            count += 1
        places.append(count)
    if rest != 1:
        return str(value)
    digits = max(places)
    if not digits:
        return str(value.numerator)
    scale = 10 ** digits
    units = abs(value.numerator) * scale // value.denominator
    whole, part = divmod(units, scale)
    return f"{'-' if value < 0 else ''}{whole}.{part:0{digits}d}"
