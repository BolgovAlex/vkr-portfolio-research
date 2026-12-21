"""Прямой пересчет счета и точная проверка моста NAV"""

from dataclasses import dataclass
from fractions import Fraction

from controls import DIRECTIONS, RATE


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@dataclass(frozen=True)
class Position:
    held: int
    signal_mark: Fraction
    close_mark: Fraction


@dataclass(frozen=True)
class Account:
    cash: Fraction
    reserve: Fraction
    signal_rights: Fraction
    signal_equity: Fraction
    signal_nav: Fraction
    payment: Fraction
    closing_rights: Fraction
    before_trade_close_equity: Fraction
    archive_cash: Fraction
    archive_pending: Fraction
    archive_equity: Fraction
    archive_fee: Fraction
    archive_nav: Fraction


@dataclass(frozen=True)
class Orders:
    requested: int
    filled: int
    gross: Fraction
    fee: Fraction

    @property
    def canceled(self):
        return self.requested - self.filled


@dataclass(frozen=True)
class Flows:
    buy: Orders
    sell: Orders
    walk: Fraction
    close_equity: Fraction


@dataclass(frozen=True)
class Posting:
    free_after_reserve: Fraction
    buy_debit: Fraction
    released: Fraction
    cash_before_payment: Fraction
    pending: Fraction
    cash: Fraction
    equity: Fraction
    rights: Fraction
    fee: Fraction
    nav: Fraction


def opening_account(row, state, positions, orders):
    """Проверить комплектность, разложение NAV на сигнале и фондирование"""
    require(len(orders) == int(row["orders"]), "account_order_count")
    for order in orders:
        position = positions.get(order.security_id)
        require(position is not None, f"order_without_position:{order.security_id}")
        require((position.held, position.close_mark) == (order.held, order.close_usd),
                f"order_position_mismatch:{order.security_id}")
        require(order.side != "SELL" or order.qty <= position.held,
                f"oversold_position:{order.security_id}")
    for sid, position in positions.items():
        require(position.held >= 0 and position.close_mark > 0 and position.signal_mark > 0,
                f"invalid_position:{sid}")
    signal_equity = sum(p.held * p.signal_mark for p in positions.values())
    before_trade_close_equity = sum(p.held * p.close_mark for p in positions.values())
    cash = Fraction(row["signal_cash_usd"])
    signal_rights = Fraction(state["rights_usd"])
    signal_nav = cash + signal_equity + signal_rights
    require(Fraction(state["unsettled_usd"]) == 0, "opening_pending_nonzero")
    require(cash == Fraction(state["settled_usd"]) and cash >= 0, "opening_cash_mismatch")
    require(0 < signal_nav == Fraction(row["signal_nav_usd"]) == Fraction(state["nav_usd"]),
            "signal_nav_mismatch")
    reserve = sum(order.qty * order.limit_usd * (1 + RATE) for order in orders if order.side == "BUY")
    require(0 <= reserve == Fraction(row["reserved_usd"]) <= cash, "unfunded_or_incorrect_reserve")
    return Account(
        cash, reserve, signal_rights, signal_equity, signal_nav,
        Fraction(row["payment_after_trades_usd"]), Fraction(row["closing_rights_usd"]), before_trade_close_equity,
        Fraction(row["archive_cash_usd"]), Fraction(row["archive_pending_usd"]), Fraction(row["archive_equity_usd"]),
        Fraction(row["archive_fee_usd"]), Fraction(row["archive_nav_usd"]),
    )


def flows_for(positions, orders, controls):
    trades = {row.order_key: row for row in controls}
    require(len(trades) == len(controls) and trades.keys() == {order.key for order in orders}, "fill_keys")
    before = {sid: p.held for sid, p in positions.items()}
    after = before.copy()
    by_side = {"BUY": [], "SELL": []}
    for order in orders:
        row = trades[order.key]
        q, price_effect = row.filled, row.walk_usd
        d = DIRECTIONS[order.side]
        maximum_effect = q * d * (order.limit_usd - order.close_usd)
        require(row.qty == order.qty and row.capacity >= 0 and q == min(order.qty, row.capacity),
                f"filled_quantity:{order.security_id}")
        require(0 <= price_effect <= maximum_effect and row.gross_usd == q * order.close_usd + d * price_effect,
                f"fill_cost:{order.security_id}")
        require(row.fee_usd == row.gross_usd * RATE, f"fill_commission:{order.security_id}")
        if d == -1:
            require(q <= before[order.security_id], f"oversold_position:{order.security_id}")
        else:
            require(row.gross_usd + row.fee_usd <= order.qty * order.limit_usd * (1 + RATE),
                    f"buy_above_reserve:{order.security_id}")
        after[order.security_id] += d * q
        require(after[order.security_id] >= 0, f"negative_closing_position:{order.security_id}")
        by_side[order.side].append(row)

    def totals(rows):
        return Orders(sum(r.qty for r in rows), sum(r.filled for r in rows),
                      sum(r.gross_usd for r in rows), sum(r.fee_usd for r in rows))

    return Flows(totals(by_side["BUY"]), totals(by_side["SELL"]),
                 sum(row.walk_usd for row in trades.values()),
                 sum(after[sid] * p.close_mark for sid, p in positions.items()))


def anchor(account):
    return account.cash + account.payment + account.closing_rights + account.before_trade_close_equity


def validate_posting(account, flows, posting):
    require(posting.free_after_reserve == account.cash - account.reserve >= 0, "initial_free_cash")
    require(posting.buy_debit == flows.buy.gross + flows.buy.fee, "buy_debit_or_double_commission")
    require(posting.released >= 0 and posting.released + posting.buy_debit == account.reserve, "reserve_release")
    require(posting.cash_before_payment == account.cash - posting.buy_debit and
            posting.cash_before_payment >= 0, "cash_before_payment")
    require(posting.cash == posting.cash_before_payment + account.payment, "payment_or_premature_sale_cash")
    require(posting.pending == flows.sell.gross - flows.sell.fee, "sale_pending")
    require(posting.rights == account.closing_rights and posting.equity == flows.close_equity, "closing_marks")
    require(posting.fee == flows.buy.fee + flows.sell.fee, "booked_commission")
    require(posting.nav == posting.cash + posting.pending + posting.rights + posting.equity, "nav_components")
    require(posting.nav == anchor(account) - flows.walk - posting.fee, "nav_from_positions")


def post(account, flows):
    free = account.cash - account.reserve
    debit = flows.buy.gross + flows.buy.fee
    released = account.reserve - debit
    before_payment = free + released
    pending = flows.sell.gross - flows.sell.fee
    cash = before_payment + account.payment
    nav = cash + pending + flows.close_equity + account.closing_rights
    posting = Posting(free, debit, released, before_payment, pending, cash, flows.close_equity,
                      account.closing_rights, flows.buy.fee + flows.sell.fee, nav)
    validate_posting(account, flows, posting)
    return posting


def validate_archive(account, orders, controls, posting):
    trades = {row.order_key: row for row in controls}
    for order in orders:
        row = trades[order.key]
        require((row.filled, row.walk_usd, row.gross_usd, row.fee_usd) ==
                (order.qty, 0, order.qty * order.close_usd, order.archive_fee_usd),
                f"zero_radius_order_archive:{order.security_id}")
    got = (posting.cash, posting.pending, posting.equity, posting.fee, posting.nav)
    want = (account.archive_cash, account.archive_pending, account.archive_equity, account.archive_fee, account.archive_nav)
    for field, a, b in zip(("cash", "pending", "equity", "fee", "nav"), got, want):
        require(a == b, f"zero_radius_archive_{field}")
