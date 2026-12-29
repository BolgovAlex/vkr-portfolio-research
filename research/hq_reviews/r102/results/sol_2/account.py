"""Изолированный переход двухбумажного счета TEST"""

from dataclasses import asdict, dataclass
from itertools import islice

from reuse_r101 import add_month


SYMBOLS = ("TEST_A", "TEST_B")
CENT = 10_000
USD = 1_000_000
FEE_BP = 3
START = 100_000 * USD


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: int
    mark_cents: int | None


@dataclass(frozen=True)
class Claim:
    symbol: str
    kind: str
    amount_micro: int
    origin: str
    due: str | None


@dataclass(frozen=True)
class State:
    month: str
    cash_micro: int
    positions: tuple[Position, ...]
    claims: tuple[Claim, ...] = ()


@dataclass(frozen=True)
class Instruction:
    target: int | None
    limit_cents: int | None
    execution_cents: int | None
    mark_cents: int | None
    right_micro_per_share: int = 0


def require(condition, key):
    if not condition:
        raise ValueError(f"{key} - нарушено правило счета TEST")


def nonnegative(value):
    return type(value) is int and value >= 0


def valid_price(price):
    return price is None or (type(price) is int and price > 0)


def initial(month):
    add_month(month, 0)
    return State(month, START, tuple(Position(symbol, 0, None) for symbol in SYMBOLS))


def validate(state):
    require(add_month(state.month, 0) == state.month and nonnegative(state.cash_micro), "state")
    require(tuple(p.symbol for p in state.positions) == SYMBOLS, "state/positions")
    for pos in state.positions:
        require(nonnegative(pos.qty) and valid_price(pos.mark_cents), pos.symbol)
    for claim in state.claims:
        require(claim.symbol in SYMBOLS and claim.kind in ("SALE", "RIGHT") and nonnegative(claim.amount_micro),
                "state/claim")
        require(add_month(claim.origin, 0) <= state.month and
                (claim.due is None or add_month(claim.due, 0) > state.month), "state/claim_date")


def checkpoint(state):
    return {"scope": "TEST", **asdict(state)}


def restore(serialized):
    require(serialized["scope"] == "TEST", "scope")
    result = State(serialized["month"], serialized["cash_micro"],
                   tuple(Position(**row) for row in serialized["positions"]),
                   tuple(Claim(**row) for row in serialized["claims"]))
    validate(result)
    return result


def total_claims(claims, kind):
    return sum(c.amount_micro for c in claims if c.kind == kind)


def stock_value(positions):
    if any(p.qty and p.mark_cents is None for p in positions):
        return None
    return sum(p.qty*p.mark_cents*CENT for p in positions if p.qty)


def prepare_order(position, order, cash):
    require((order.target is None or nonnegative(order.target)) and nonnegative(order.right_micro_per_share)
            and all(valid_price(p) for p in (order.limit_cents, order.execution_cents, order.mark_cents)),
            (position.symbol, "instruction"))
    desired = (position.qty if order.target is None else order.target) - position.qty
    if not desired:
        return desired, 0, 0, "NO_ORDER"
    if order.limit_cents is None:
        return desired, 0, 0, "LIMIT_UNKNOWN"
    if desired < 0:
        return desired, desired, 0, "FULL"
    unit_cost = order.limit_cents*(CENT+FEE_BP)
    given = min(desired, cash//unit_cost)
    code = "FULL" if given == desired else "CASH_CLIPPED" if given else "NO_RESERVE"
    return desired, given, unit_cost*given, code


def execute(submitted, order):
    if not submitted:
        return 0, "NO_ORDER"
    price = order.execution_cents
    if price is None:
        return 0, "PRICE_UNKNOWN"
    if (price > order.limit_cents if submitted > 0 else price < order.limit_cents):
        return 0, "LIMIT_REJECTED"
    return submitted, "FILLED"


def advance(state, month, instructions):
    """Погасить старые суммы, зарезервировать A и B, затем применить исполнения"""
    validate(state)
    require(month == add_month(state.month) and instructions.keys() == set(SYMBOLS), "step/month_or_symbol")
    paid = tuple(c for c in state.claims if c.due == month)
    pending = tuple(c for c in state.claims if c.due != month)
    sale_paid, rights_paid = total_claims(paid, "SALE"), total_claims(paid, "RIGHT")
    opening_cash = state.cash_micro + sale_paid + rights_paid
    budget = opening_cash
    order_rows, next_positions = [], []
    earned = purchase = proceeds = fees = buy_gross = sale_gross = 0
    due = add_month(month)
    for position in state.positions:
        order = instructions[position.symbol]
        desired, submitted, reserve, allocation = prepare_order(position, order, budget)
        budget -= reserve
        earned_part = position.qty * order.right_micro_per_share
        earned += earned_part
        if earned_part:
            pending += (Claim(position.symbol, "RIGHT", earned_part, month, due),)
        filled, execution = execute(submitted, order)
        fee = abs(filled)*order.execution_cents*FEE_BP if filled else 0
        gross = abs(filled)*order.execution_cents*CENT if filled else 0
        fees += fee
        if filled > 0:
            buy_gross += gross
            purchase += gross+fee
        if filled < 0:
            sale_gross += gross
            proceeds += gross-fee
            pending += (Claim(position.symbol, "SALE", gross-fee, month, due),)
        closing = Position(position.symbol, position.qty + filled, order.mark_cents)
        next_positions.append(closing)
        status = "UNKNOWN" if allocation == "LIMIT_UNKNOWN" or execution == "PRICE_UNKNOWN" else (
            "STOP" if allocation == "NO_RESERVE" or execution == "LIMIT_REJECTED" else "OK")
        order_rows.append(dict(
            month=month, symbol=position.symbol, status=status, old=position.qty,
            target=position.qty+desired, desired=desired, submitted=submitted, filled=filled, closing=closing.qty,
            limit_cents=order.limit_cents, execution_cents=order.execution_cents, reserve_micro=reserve,
            gross_micro=gross, fee_micro=fee, earned_micro=earned_part, allocation=allocation, execution=execution,
        ))
    require(purchase <= opening_cash-budget <= opening_cash, "reserve")
    cash = opening_cash - purchase
    following = State(month, cash, tuple(next_positions), pending)
    stocks, old_stocks = stock_value(following.positions), stock_value(state.positions)
    sales, rights = total_claims(pending, "SALE"), total_claims(pending, "RIGHT")
    old_claims = sum(c.amount_micro for c in state.claims)
    nav = cash + sales + rights + stocks if stocks is not None else None
    prev_nav = state.cash_micro + old_claims + old_stocks if old_stocks is not None else None
    expected = None
    if nav is not None and prev_nav is not None:
        expected = stocks-old_stocks + sale_gross-buy_gross + earned-fees
        require(nav-prev_nav == expected, "nav")
    status = "STOP" if any(r["status"] == "STOP" for r in order_rows) else (
        "UNKNOWN" if stocks is None or any(c.due is None for c in pending)
        or any(r["status"] == "UNKNOWN" for r in order_rows) else "OK")
    return following, dict(
        month=month, scope="TEST", status=status,
        previous_cash_micro=state.cash_micro, sale_paid_micro=sale_paid, rights_paid_micro=rights_paid,
        opening_cash_micro=opening_cash, reserve_micro=opening_cash-budget, buy_paid_micro=purchase,
        sale_credited_next_micro=proceeds, earned_micro=earned, fees_micro=fees,
        cash_micro=cash, sales_micro=sales, rights_micro=rights, stocks_micro=stocks, nav_micro=nav,
        prior_nav_micro=prev_nav, expected_delta_micro=expected,
        **{f"{r['symbol']}_{k}": r[k] for r in order_rows for k in ("old", "target", "submitted", "filled", "closing")},
    ), order_rows


def prescribed(months):
    targets = {"01": (100, 50), "07": (60, 80), "12": (40, 70)}
    prices = (1000, 2000)
    for month in months:
        phase = month[-2:]
        values = targets.get(phase, (None, None))
        rates = (250_000, 100_000) if phase in ("07", "12") else (0, 0)
        yield month, {s: Instruction(q, p, p, p, rate) for s, q, p, rate in zip(SYMBOLS, values, prices, rates, strict=True)}


def replay(state, steps, limit=None):
    rows, orders = [], []
    for month, instruction in steps if limit is None else islice(steps, limit):
        state, row, detail = advance(state, month, instruction)
        rows.append(row)
        orders.extend(r for r in detail if r["desired"])
    return state, rows, orders
