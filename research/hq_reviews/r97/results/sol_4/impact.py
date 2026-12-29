"""Механическая оценка R93 и прямой ценовой расход двух готовых префиксов"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

from r97_sol4_prices import (
    BP, CENT_MICRO, MODELS, YEARS, Issue, check, commission, continuous_cost, identifier, integer, iso, need,
    price_cost, shifted_price, within_limit,
)

MECHANICAL_FIELDS = (
    "base_slip_micro", "base_continuous_slip_micro", "base_tick_extra_micro", "base_fee_delta_micro",
    "mechanical_effect_micro", "limit_conflicts",
)
DIRECT_FIELDS = ("slip_micro", "continuous_slip_micro", "tick_extra_micro")


@dataclass(frozen=True)
class Header:
    year: str
    model: str
    through: str

    @property
    def initial(self) -> str:
        return f"{int(self.year) - 1}-12-31"

    def meta(self) -> dict[str, str]:
        return {"year": self.year, "model": self.model, "through": self.through}

    @classmethod
    def read(cls, raw, key: str):
        check(isinstance(raw, dict), key, "EXPECTED_PATH")
        check(raw.get("synthetic") is True, key, "SYNTHETIC_INPUT_REQUIRED")
        year, model = need(raw, "year", key), need(raw, "model", key)
        check(year in YEARS and model in MODELS, key, "INVALID_YEAR_OR_MODEL")
        through = iso(need(raw, "through", key), f"{key}/through")
        result = cls(year, model, through)
        check(result.initial <= through <= f"{year}-12-31", key, "THROUGH_OUTSIDE_YEAR")
        return result


@dataclass(frozen=True)
class Order:
    signal: str
    day: str
    security: str
    change: int
    qty: int
    limit: int
    close: int
    price: int
    fee: int

    @property
    def key(self) -> tuple[str, str, str]:
        return self.signal, self.day, self.security

    @classmethod
    def read(cls, row: dict, key: str, day: str, signal: str, security: str, changed: bool):
        change = integer(row, "order_change", key)
        qty = integer(row, "filled", key)
        limit = integer(row, "limit_cents", key, 1)
        close = integer(row, "close_cents", key, 1)
        price = integer(row, "price_cents", key, 1)
        fee = integer(row, "fee_micro", key, 0)
        check(change != 0, key, "ZERO_ORDER")
        expected = shifted_price(close, change) if changed else close
        check(price == expected, key, "EXECUTION_PRICE_MISMATCH")
        check(qty == (change if within_limit(price, change, limit) else 0), key, "FILL_OR_LIMIT_MISMATCH")
        check(fee == commission(qty, price), key, "COMMISSION_MISMATCH")
        return cls(signal, day, security, change, qty, limit, close, price, fee)


@dataclass(frozen=True)
class Control:
    daily: dict[str, dict]
    orders: dict[tuple[str, str, str], Order]


def records(path: dict, name: str, key: str) -> list[dict]:
    items = need(path, name, key)
    check(isinstance(items, list) and all(isinstance(row, dict) for row in items), key, "EXPECTED_RECORD_LIST")
    return items


def _signal(row: dict, key: str, allow_none: bool = False) -> str | None:
    if allow_none and "signal" in row and row["signal"] is None:
        return None
    return iso(need(row, "signal", key), key)


def _key(row: dict, key: str, days: dict[str, dict]) -> tuple[str, str, str]:
    day = iso(need(row, "date", key), key)
    security = identifier(need(row, "security_id", key), key)
    signal = iso(need(row, "signal", key), key)
    check(day in days and signal < day and signal == days[day]["signal"], key, "ROW_OUTSIDE_CONFIRMED_SESSION")
    return signal, day, security


def _days(raw: dict, meta: Header, name: str) -> dict[str, dict]:
    daily = {}
    previous = meta.initial
    for index, row in enumerate(records(raw, "daily", f"{name}/daily")):
        key = f"{name}/daily/{index}"
        day = iso(need(row, "date", key), key)
        check(previous < day <= meta.through, key, "DAY_OUTSIDE_PREFIX_OR_REPEATED")
        signal = _signal(row, key, allow_none=True)
        check(signal is None or meta.initial <= signal < day, key, "SIGNAL_OUTSIDE_PREFIX")
        daily[day] = {
            "signal": signal, **{field: integer(row, field, key, 0) for field in
                                ("fees_micro", "gross_micro", "slip_micro", "earned_micro", "paid_micro")},
        }
        previous = day
    if not daily:
        raise Issue("UNKNOWN", f"{name}/daily", "NO_CONFIRMED_TRANSITION")
    check(previous == meta.through, f"{name}/through", "LAST_DAY_MISMATCH")
    return daily


def _orders(raw: dict, days: dict[str, dict], name: str, changed: bool) -> dict[tuple[str, str, str], Order]:
    result = {}
    for index, row in enumerate(records(raw, "orders", f"{name}/orders")):
        label = f"{name}/orders/{index}"
        signal, day, security = _key(row, label, days)
        key = signal, day, security
        check(key not in result, label, "DUPLICATE_ORDER")
        result[key] = Order.read(row, label, day, signal, security, changed)
    return result


def _check_lots(raw: dict, days, orders, name: str) -> None:
    seen, submissions = set(), set()
    for index, row in enumerate(records(raw, "lots", f"{name}/lots")):
        label = f"{name}/lots/{index}"
        key = _key(row, label, days)
        check(key not in seen, label, "DUPLICATE_LOT")
        seen.add(key)
        submitted, filled = (integer(row, field, label) for field in ("submitted", "filled"))
        if submitted:
            order = orders.get(key)
            if order is None:
                raise Issue("UNKNOWN", label, "MISSING_ORDER_FOR_SUBMISSION")
            check((submitted, filled) == (order.change, order.qty), label, "LOT_ORDER_MISMATCH")
            submissions.add(key)
        else:
            check(filled == 0 and key not in orders, label, "FILL_WITHOUT_SUBMISSION")
    if submissions != orders.keys():
        raise Issue("UNKNOWN", f"{name}/lots", "MISSING_LOT_FOR_ORDER")


def _check_claims(raw: dict, days: dict[str, dict], name: str) -> None:
    seen, earned, paid = set(), defaultdict(int), defaultdict(int)
    for index, row in enumerate(records(raw, "claims", f"{name}/claims")):
        label = f"{name}/claims/{index}"
        security = identifier(need(row, "security_id", label), label)
        origin = iso(need(row, "origin", label), label)
        amount = integer(row, "amount_micro", label, 0)
        key = security, origin
        check(origin in days and key not in seen, label, "ORIGIN_OUTSIDE_PREFIX_OR_REPEATED")
        if "pay_close" not in row:
            raise Issue("UNKNOWN", label, "MISSING_PAY_CLOSE")
        pay = row["pay_close"]
        if pay is not None:
            paid_day = iso(pay, label)
            check(paid_day in days and paid_day >= origin, label, "PAY_CLOSE_OUTSIDE_PREFIX_OR_BEFORE_ORIGIN")
            paid[paid_day] += amount
        seen.add(key)
        earned[origin] += amount
    for day, amounts in days.items():
        check((earned[day], paid[day]) == (amounts["earned_micro"], amounts["paid_micro"]),
              f"{name}/daily/{day}", "CLAIM_FLOW_MISMATCH")


def _recorded(raw: dict, meta: Header, name: str, changed: bool) -> Control:
    days = _days(raw, meta, name)
    orders = _orders(raw, days, name, changed)
    _check_lots(raw, days, orders, name)
    _check_claims(raw, days, name)
    by_day = defaultdict(list)
    for order in orders.values():
        by_day[order.day].append(order)
    for day, source in days.items():
        fills = by_day[day]
        amounts = (
            sum(abs(order.qty) * order.price * CENT_MICRO for order in fills),
            sum(order.fee for order in fills),
            sum(price_cost(order.qty, order.close, order.price) for order in fills),
        )
        check(amounts == (source["gross_micro"], source["fees_micro"], source["slip_micro"]),
              f"{name}/daily/{day}", "ORDER_TOTALS_MISMATCH")
    return Control(days, orders)


def _mechanical(order: Order) -> dict:
    price = shifted_price(order.close, order.change)
    slip = price_cost(order.qty, order.close, price)
    cont = continuous_cost(order.qty, order.close)
    fee_delta = commission(order.qty, price) - order.fee
    bp = Fraction(BP * abs(price - order.close), order.close) if order.qty else None
    return {
        "signal": order.signal, "date": order.day, "security_id": order.security,
        "side": "BUY" if order.change > 0 else "SELL", "quantity": order.qty, "close_cents": order.close,
        "limit_cents": order.limit, "hypothetical_price_cents": price, "effective_bp_q": str(bp) if bp is not None else "",
        "base_nominal_micro": abs(order.qty) * order.close * CENT_MICRO,
        "base_slip_micro": slip, "base_continuous_slip_micro": cont, "base_tick_extra_micro": slip - cont,
        "base_fee_delta_micro": fee_delta, "mechanical_effect_micro": -slip - fee_delta,
        "limit_conflicts": int(bool(order.qty) and not within_limit(price, order.change, order.limit)),
    }


def _direct(order: Order) -> dict[str, int]:
    slip = price_cost(order.qty, order.close, order.price)
    cont = continuous_cost(order.qty, order.close)
    return {"slip_micro": slip, "continuous_slip_micro": cont, "tick_extra_micro": slip - cont}


def _totals(rows: list[dict], fields: tuple[str, ...]) -> dict[str, int]:
    return {field: sum(row[field] for row in rows) for field in fields}


def mechanical(base):
    """Только статическая арифметика на подтвержденном R93"""

    try:
        meta = Header.read(base, "base")
        old = _recorded(base, meta, "base", changed=False)
        rows = [_mechanical(old.orders[key]) for key in sorted(old.orders)]
        return {
            "status": "OK", **meta.meta(), "transitions": len(old.daily), "rows": rows,
            "totals": _totals(rows, (*MECHANICAL_FIELDS, "base_nominal_micro")),
        }
    except Issue as error:
        return error.result()


def analyze(base, changed):
    """Сравнивает принятые записи одной модели на общем ненулевом префиксе"""

    try:
        meta = Header.read(base, "base")
        check(meta == Header.read(changed, "changed"), "comparison", "PREFIX_KEY_MISMATCH")
        old = _recorded(base, meta, "base", changed=False)
        new = _recorded(changed, meta, "changed", changed=True)
        check(tuple(old.daily) == tuple(new.daily), "comparison/daily", "DIFFERENT_CONFIRMED_DATES")
        base_days, changed_days = defaultdict(list), defaultdict(list)
        for order in old.orders.values():
            base_days[order.day].append(_mechanical(order))
        for order in new.orders.values():
            changed_days[order.day].append(_direct(order))
        rows = [
            {"date": day, **_totals(base_days[day], MECHANICAL_FIELDS), **_totals(changed_days[day], DIRECT_FIELDS)}
            for day in old.daily
        ]
        all_keys = old.orders.keys() | new.orders.keys()
        old_qty = {key: order.qty for key, order in old.orders.items()}
        new_qty = {key: order.qty for key, order in new.orders.items()}
        first_fill_change = min((key[1] for key in all_keys if old_qty.get(key, 0) != new_qty.get(key, 0)), default=None)
        return {
            "status": "OK", **meta.meta(), "transitions": len(rows),
            "totals": {**_totals(rows, (*MECHANICAL_FIELDS, *DIRECT_FIELDS)), "first_fill_change": first_fill_change},
            "rows": rows,
        }
    except Issue as error:
        return error.result()
