"""Помесячный переход счета TEST без календарного обнуления"""

from dataclasses import asdict, dataclass, replace
from itertools import islice

from calendar_inputs import add_month


CENT = 10_000
USD = 1_000_000
START = 100_000 * USD
FEE_BP = 3


@dataclass(frozen=True)
class Claim:
    kind: str
    amount_micro: int
    origin: str
    due: str | None


@dataclass(frozen=True)
class State:
    month: str
    cash_micro: int
    quantity: int
    mark_cents: int | None
    claims: tuple[Claim, ...] = ()


@dataclass(frozen=True)
class Step:
    month: str
    trade_cents: int | None
    mark_cents: int | None
    buy: int = 0
    sell: int = 0
    right_micro_per_share: int = 0
    sale_due: str | None = None
    right_due: str | None = None
    symbol: str = "TEST"


def check(condition, name):
    if not condition:
        raise ValueError(f"{name} - нарушено правило счета TEST")


def initial(month_before_start):
    add_month(month_before_start, 0)
    return State(month_before_start, START, 0, None)


def export_state(state):
    return {"symbol": "TEST", **asdict(state)}


def restore_state(payload):
    check(payload["symbol"] == "TEST", "symbol")
    state = State(payload["month"], payload["cash_micro"], payload["quantity"], payload["mark_cents"],
                  tuple(Claim(**item) for item in payload["claims"]))
    validate_state(state)
    return state


def known_price(value):
    return value is None or (type(value) is int and value > 0)


def nonnegative_integer(value):
    return type(value) is int and value >= 0


def validate_state(state):
    add_month(state.month, 0)
    check(nonnegative_integer(state.cash_micro) and nonnegative_integer(state.quantity)
          and known_price(state.mark_cents), "state")
    for item in state.claims:
        check(item.kind in ("SALE", "RIGHT") and nonnegative_integer(item.amount_micro), "claim")
        check(add_month(item.origin, 0) <= state.month
              and (item.due is None or add_month(item.due, 0) > state.month), "claim/month")


def by_kind(claims, kind):
    return sum(c.amount_micro for c in claims if c.kind == kind)


def stock_value(qty, mark):
    return 0 if not qty else qty*mark*CENT if mark is not None else None


def valuation(cash, qty, mark, claims):
    stocks = stock_value(qty, mark)
    return None if stocks is None else cash + stocks + sum(c.amount_micro for c in claims)


def purchase(step, cash, unknown_receipts):
    if not step.buy:
        return 0, 0, "NO_ORDER"
    if step.trade_cents is None:
        return 0, 0, "PRICE_UNKNOWN"
    total = step.buy*step.trade_cents*(CENT+FEE_BP)
    if total > cash:
        return 0, 0, "CASH_UNKNOWN" if total <= cash+unknown_receipts else "INSUFFICIENT_CASH"
    return step.buy, total, "OK"


def sale(step, held):
    if not step.sell:
        return 0, "NO_ORDER"
    if step.sell > held:
        return 0, "INSUFFICIENT_STOCK"
    if step.trade_cents is None:
        return 0, "PRICE_UNKNOWN"
    return step.sell, "OK"


def advance(state, step):
    """Погасить известные требования, начислить права, провести независимые заявки"""
    validate_state(state)
    check(step.symbol == "TEST" and step.month == add_month(state.month), "symbol/month")
    check(all(nonnegative_integer(x) for x in (step.buy, step.sell, step.right_micro_per_share))
          and known_price(step.trade_cents) and known_price(step.mark_cents), "step")
    for term in (step.sale_due, step.right_due):
        check(term is None or add_month(term, 0) > step.month, "term")

    paid = tuple(c for c in state.claims if c.due == step.month)
    pending = tuple(c for c in state.claims if c.due != step.month)
    sale_paid, rights_paid = by_kind(paid, "SALE"), by_kind(paid, "RIGHT")
    opening_cash = state.cash_micro + sale_paid + rights_paid
    unknown_receipts = sum(c.amount_micro for c in pending if c.due is None)
    held = state.quantity
    earned = held * step.right_micro_per_share
    if earned:
        pending += (Claim("RIGHT", earned, step.month, step.right_due),)

    purchased, debit, buy_status = purchase(step, opening_cash, unknown_receipts)
    sold, sale_status = sale(step, held)
    net_sale = sold*step.trade_cents*(CENT-FEE_BP) if sold else 0
    if sold:
        pending += (Claim("SALE", net_sale, step.month, step.sale_due),)

    fee = (purchased+sold)*step.trade_cents*FEE_BP if purchased or sold else 0
    cash, qty = opening_cash-debit, held+purchased-sold
    following = State(step.month, cash, qty, step.mark_cents, pending)
    marked = stock_value(qty, step.mark_cents)
    nav = valuation(cash, qty, step.mark_cents, pending)
    previous = valuation(state.cash_micro, held, state.mark_cents, state.claims)
    expected_delta = None
    if previous is not None and nav is not None and (not held or step.mark_cents is not None):
        move = held*(step.mark_cents-state.mark_cents)*CENT if held else 0
        deviation = (purchased-sold)*(step.mark_cents-step.trade_cents)*CENT if purchased != sold else 0
        expected_delta = move + deviation + earned - fee
        check(nav-previous == expected_delta, "nav")

    settled_status = "UNKNOWN" if any(c.due is None for c in pending) else "OK"
    statuses = (buy_status, sale_status, settled_status, "UNKNOWN" if nav is None else "OK")
    status = "STOP" if any(v.startswith("INSUFFICIENT") for v in statuses) else (
        "UNKNOWN" if any("UNKNOWN" in v for v in statuses) else "OK")
    sales, rights = by_kind(pending, "SALE"), by_kind(pending, "RIGHT")
    return following, dict(
        month=step.month, symbol=step.symbol, status=status,
        buy_status=buy_status, sell_status=sale_status, settlement_status=settled_status,
        nav_status="UNKNOWN" if nav is None else "OK", opening_qty=held, bought=purchased, sold=sold, quantity=qty,
        mark_cents=step.mark_cents, price_cents=step.trade_cents,
        opening_cash_micro=opening_cash, buy_debit_micro=debit, sale_amount_micro=net_sale,
        sale_paid_micro=sale_paid, rights_paid_micro=rights_paid, earned_micro=earned, fee_micro=fee,
        cash_micro=cash, sales_micro=sales, rights_micro=rights, stocks_micro=marked, nav_micro=nav,
        prior_nav_micro=previous, expected_delta_micro=expected_delta, early_sale_cash_micro=cash+sales,
    )


def instructions(months):
    for month in months:
        calendar_month = month[-2:]
        sale = 40 if calendar_month == "07" else 60 if calendar_month == "12" else 0
        rights = 250_000 if sale else 0
        yield Step(month, 1000, 1000, buy=100 if calendar_month == "01" else 0, sell=sale,
                   right_micro_per_share=rights, sale_due=add_month(month) if sale else None,
                   right_due=add_month(month) if rights else None)


def replay(state, steps, limit=None):
    """Взять ровно указанный префикс инструкций, без предварительной загрузки"""
    rows = []
    items = steps if limit is None else islice(steps, limit)
    for step in items:
        state, row = advance(state, step)
        rows.append(row)
    return state, rows


def cash_only_replay(state, steps):
    """Контроль ошибочного переноса только кассы, вне основного модуля"""
    rows, dropped_sales, dropped_rights = [], 0, 0
    for step in steps:
        if step.month.endswith("-01"):
            dropped_sales += by_kind(state.claims, "SALE")
            dropped_rights += by_kind(state.claims, "RIGHT")
            state = replace(state, claims=())
        state, row = advance(state, step)
        rows.append(dict(**row, dropped_sales_micro=dropped_sales, dropped_rights_micro=dropped_rights))
    return rows
