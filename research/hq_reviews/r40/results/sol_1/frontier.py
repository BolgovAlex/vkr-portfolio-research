"""Точная граница гарантии на одном фиксированном пакете"""

from bisect import bisect_left
from dataclasses import dataclass, replace
from fractions import Fraction

from research.hq_reviews.r20.results.sol_1.run import FEE_FACTOR
from research.hq_reviews.r39.results.sol_1.execution import (
    EQUITY_CAP,
    ISSUE_CAP,
    Account,
    _effects,
    _minimum,
    _orders,
)


PRICES = ("MARK", "LIMIT")
REGIMES = ("INDEPENDENT", "SOLD")


@dataclass(frozen=True)
class Minimum:
    slack: Fraction
    filled_signed: dict[str, int]


@dataclass(frozen=True)
class Check:
    alpha: Fraction
    package: dict[str, int]
    reserve: Fraction
    nav: Minimum
    total: Minimum
    security_id: str
    issue: Minimum

    @property
    def passes(self):
        return self.nav.slack > 0 and min(self.total.slack, self.issue.slack) >= 0


@dataclass(frozen=True)
class Frontier:
    right: Fraction
    included: bool
    last: Check | None
    first_failure: Check | None


class PartialFills:
    def __init__(self, account: Account, changes: dict[str, int], price: str, regime: str):
        if price not in PRICES or regime not in REGIMES:
            raise ValueError("Ожидается цена MARK или LIMIT и режим INDEPENDENT или SOLD")
        orders = _orders(account, changes)
        self.account = account
        self.effects = _effects(account, orders, price)
        self.fixed_sales = {sid for sid, effect in self.effects.items()
                            if effect.side < 0 and regime == "SOLD"}
        self.reserve_per_share = {sid: Fraction(order.limit_cents, 100) * FEE_FACTOR
                                  for sid, order in orders.items() if order.shares > 0}
        self.nav_steps = {sid: effect.nav for sid, effect in self.effects.items()}
        self.total_steps = {sid: EQUITY_CAP * effect.nav - effect.equity
                            for sid, effect in self.effects.items()}
        self.issue_steps = {sid: ISSUE_CAP * effect.nav for sid, effect in self.effects.items()}

    def at(self, alpha: Fraction) -> Check:
        if type(alpha) not in (int, Fraction) or not 0 <= alpha <= 1:
            raise ValueError("Требуется точная доля от 0 до 1")
        alpha = Fraction(alpha)
        sized = {sid: replace(effect, size=alpha.numerator * effect.size // alpha.denominator)
                 if effect.side > 0 else effect for sid, effect in self.effects.items()}
        free = {sid: effect for sid, effect in sized.items() if sid not in self.fixed_sales}
        fixed = {sid: sized[sid] for sid in sorted(self.fixed_sales)}
        fixed_fills = {sid: -effect.size for sid, effect in fixed.items()}

        def minimum(start, slopes):
            start += sum(slopes[sid] * effect.size for sid, effect in fixed.items())
            slack, filled = _minimum(start, slopes, free)
            return Minimum(slack, filled | fixed_fills)

        start_nav = self.account.nav
        nav = minimum(start_nav, self.nav_steps)
        total = minimum(EQUITY_CAP * start_nav - self.account.equity, self.total_steps)
        issues = {}
        for sid, holding in self.account.holdings.items():
            slopes = self.issue_steps.copy()
            slopes[sid] -= sized[sid].equity
            issues[sid] = minimum(ISSUE_CAP * start_nav - holding.value, slopes)
        tightest = min(issues, key=lambda sid: (issues[sid].slack, sid))
        package = {sid: effect.side * effect.size for sid, effect in sized.items()}
        reserve = sum((sized[sid].size * cost for sid, cost in self.reserve_per_share.items()), Fraction())
        return Check(alpha, package, reserve, nav, total, tightest, issues[tightest])

    def frontier(self) -> Frontier:
        zero = self.at(Fraction())
        if not zero.passes:
            return Frontier(zero.alpha, False, None, zero)

        full = self.at(Fraction(1))
        if full.passes:
            return Frontier(full.alpha, True, full, None)

        sizes = {effect.size for effect in self.effects.values() if effect.side > 0}
        points = sorted({zero.alpha} | {Fraction(k, size) for size in sizes for k in range(1, size + 1)})
        # Допустимые множества исполнений вложены при росте доли покупок
        failure = bisect_left(points, True, key=lambda alpha: not self.at(alpha).passes)
        return Frontier(points[failure], False, self.at(points[failure - 1]), self.at(points[failure]))
