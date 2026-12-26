"""Точные границы запасов при независимом частичном исполнении"""
from dataclasses import dataclass
from fractions import Fraction

from research.hq_reviews.r20.results.sol_1 import run as rules
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import require
from research.hq_reviews.r38.results.sol_1.exit_margins import EQUITY_CAP, ISSUE_CAP, SELL_FEE


@dataclass(frozen=True)
class Holding:
    shares: int
    mark: Fraction
    active: bool

    @property
    def value(self):
        return self.shares * self.mark


@dataclass(frozen=True)
class Account:
    model: str
    signal: str
    settled: Fraction
    unsettled: Fraction
    rights: Fraction
    holdings: dict[str, Holding]

    @property
    def equity(self):
        return sum((holding.value for holding in self.holdings.values()), Fraction())

    @property
    def nav(self):
        return self.settled + self.unsettled + self.rights + self.equity


@dataclass(frozen=True)
class Effect:
    size: int
    side: int
    equity: Fraction
    settled: Fraction
    unsettled: Fraction

    @property
    def nav(self):
        return self.equity + self.settled + self.unsettled


def _orders(account, changes):
    key = account.model, account.signal
    require(account.holdings.keys() == changes.keys(), key, "неполный или лишний состав пакета", "UNKNOWN")
    orders = {}
    for sid, held in sorted(account.holdings.items()):
        issue = *key, sid
        change = changes[sid]
        require(type(change) is int, issue, "изменение должно быть целым")
        end = held.shares + change
        require(end >= 0, issue, "короткая позиция")
        require(held.active or end == 0, issue, "ненулевой остаток выбывшего выпуска")
        orders[sid] = rules.raw_order(issue, (held.shares, str(held.mark)), ("CELL", end))
    return orders


def _effects(account, orders, price):
    result = {}
    for sid, order in orders.items():
        mark = account.holdings[sid].mark
        execution = mark if price == "MARK" else Fraction(order.limit_cents, 100)
        direction = (order.shares > 0) - (order.shares < 0)
        settled = -execution * rules.FEE_FACTOR if direction > 0 else Fraction()
        unsettled = execution * (1 - SELL_FEE) if direction < 0 else Fraction()
        result[sid] = Effect(abs(order.shares), direction, mark * direction, settled, unsettled)
    return result


def _minimum(start, slopes, effects):
    """Достижимый минимум аффинной функции на целочисленном интервале каждой строки"""
    value = start
    witness = {}
    for sid, effect in effects.items():
        slope = slopes[sid]
        shares = effect.size if slope < 0 else 0
        value += shares * slope
        witness[sid] = effect.side * shares
    return value, witness


def _scenario(account, orders, price, reserve):
    effects = _effects(account, orders, price)
    nav, equity = account.nav, account.equity
    full_equity = equity + sum(effect.equity * effect.size for effect in effects.values())
    full_settled = account.settled + sum(effect.settled * effect.size for effect in effects.values())
    full_unsettled = account.unsettled + sum(effect.unsettled * effect.size for effect in effects.values())
    full_nav = full_equity + full_settled + full_unsettled + account.rights
    full80 = EQUITY_CAP * full_nav - full_equity
    nav_steps = {sid: effect.nav for sid, effect in effects.items()}
    nav_min, _ = _minimum(nav, nav_steps, effects)
    worst80, fills80 = _minimum(
        EQUITY_CAP * nav - equity,
        {sid: EQUITY_CAP * effect.nav - effect.equity for sid, effect in effects.items()},
        effects,
    )
    context = dict(model=account.model, signal=account.signal, price=price,
                   scope="CONDITIONAL", authorization="NOT_GRANTED", submission="STOP")
    issues, full_issues, worst_issues = [], {}, {}
    for sid, effect in effects.items():
        held = account.holdings[sid]
        full = ISSUE_CAP * full_nav - (held.value + effect.size * effect.equity)
        slopes = {name: ISSUE_CAP * effect.nav for name, effect in effects.items()}
        slopes[sid] -= effect.equity
        worst, fills = _minimum(ISSUE_CAP * nav - held.value, slopes, effects)
        full_issues[sid] = full
        worst_issues[sid] = worst, fills
        issues.append(dict(
            **context, security_id=sid, active=held.active, before_shares=held.shares,
            cash_limited_signed=orders[sid].shares, full_shares=held.shares + orders[sid].shares,
            full10_usd=text(full), worst10_usd=text(worst),
        ))

    full_sid = min(full_issues, key=lambda sid: (full_issues[sid], sid))
    worst_sid = min(worst_issues, key=lambda sid: (worst_issues[sid][0], sid))
    worst10, fills10 = worst_issues[worst_sid]
    unused = account.settled - reserve
    summary = dict(
        **context, full80_usd=text(full80), full10_usd=text(full_issues[full_sid]),
        worst80_usd=text(worst80), worst10_usd=text(worst10), worst10_security_id=worst_sid,
        reserve_usd=text(reserve), unused_usd=text(unused), full10_security_id=full_sid,
        full_nav_usd=text(full_nav), full_equity_usd=text(full_equity), full_settled_usd=text(full_settled),
        full_unsettled_usd=text(full_unsettled), rights_usd=text(account.rights), min_nav_usd=text(nav_min),
        holds80_all=worst80 >= 0 if nav_min > 0 else None, holds10_all=worst10 >= 0 if nav_min > 0 else None,
        cash_status="PASS" if unused >= 0 else "STOP", nav_status="PASS" if nav_min > 0 else "STOP",
    )
    witnesses = dict(
        **context, minimum_80=dict(slack_usd=text(worst80), filled_signed=fills80),
        minimum_10=dict(security_id=worst_sid, slack_usd=text(worst10), filled_signed=fills10),
    )
    return summary, issues, witnesses


def analyze_book(account: Account, changes: dict[str, int]) -> list[tuple[dict, list[dict], dict]]:
    """Две цены исполнения для одного неизменного входа решения"""
    orders = _orders(account, changes)
    reserve = sum((Fraction(order.shares * order.limit_cents, 100) * rules.FEE_FACTOR
                   for order in orders.values() if order.shares > 0), Fraction())
    return [_scenario(account, orders, price, reserve) for price in ("MARK", "LIMIT")]
