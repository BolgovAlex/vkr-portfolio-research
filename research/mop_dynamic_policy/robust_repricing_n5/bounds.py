"""Exact lower bounds for heterogeneous valuation moves and integer fills"""

from dataclasses import dataclass
from fractions import Fraction as F


FEE = F(3, 10_000)
PORT = F(4, 5)
NAME = F(1, 10)
ZERO = F(0)
PRICE_MODES = ("mark", "limit")
HYPOTHESES = ("I", "II")
STRESS_BPS = (0, 1, 10, 100)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sign(qty):
    return int(qty > 0) - int(qty < 0)


def jumps(original):
    return tuple(sorted({ZERO, F(1)} | {F(k, q) for q in original if q > 0 for k in range(1, q + 1)}))


@dataclass(frozen=True)
class Bound:
    name: str
    opening: F
    change: tuple
    moves: tuple
    strict: bool = False

    def permits(self, value):
        return value > 0 if self.strict else value >= 0


@dataclass(frozen=True)
class Point:
    alpha: F
    sizes: tuple
    slack: tuple


@dataclass(frozen=True)
class Frontier:
    zero: Point
    last: Point | None
    first_bad: Point | None
    tested: tuple


class Box:
    def __init__(self, state, mode, rho_bp, hypothesis):
        require(mode in PRICE_MODES and hypothesis in HYPOTHESES, "Unknown price mode or hypothesis")
        require(rho_bp in STRESS_BPS, "Unregistered valuation range")
        self.state, self.mode, self.hypothesis = state, mode, hypothesis
        self.rho_bp, self.rho = rho_bp, F(rho_bp, 10_000)
        self.rows = tuple(state["rows"])
        self.ids = tuple(r["key"] for r in self.rows)
        self.held = tuple(r["held"] for r in self.rows)
        self.mark = tuple(r["mark"] for r in self.rows)
        self.original = tuple(r["sent"] for r in self.rows)
        self.signs = tuple(map(sign, self.original))
        self.base_sizes = tuple(map(abs, self.original))
        self.limit = tuple(r["limit"] if r["sent"] else r["mark"] for r in self.rows)
        self.trade = self.mark if mode == "mark" else self.limit
        self.n = len(self.ids)
        require(self.n and self.ids == tuple(sorted(set(self.ids))) and
                all(x is not None and x > 0 for x in (*self.mark, *self.limit)),
                "Unsorted, duplicated or unpriced source rows")
        require(all(h >= max(0, -q) for h, q in zip(self.held, self.original, strict=True)),
                "STOP: source sale could create a short position")
        self.fixed = tuple(s < 0 and hypothesis == "II" for s in self.signs)
        self.loss = tuple(s * (a - p) + FEE * a for s, a, p in zip(self.signs, self.trade, self.mark, strict=True))
        self.reserve_cost = self.buy_debits(self.limit)
        self.trade_cost = self.buy_debits(self.trade)
        moves_none = (ZERO,) * self.n
        self.bounds = (
            Bound("cash_reserve", state["cash"], tuple(-x for x in self.reserve_cost), moves_none),
            Bound("cash_trade", state["cash"], tuple(-x for x in self.trade_cost), moves_none),
            self.price_bound("nav", F(1), (0,) * self.n, strict=True),
            self.price_bound("risky", PORT, (1,) * self.n),
            *(self.price_bound(f"name/{key}", NAME, tuple(int(j == i) for j in range(self.n)))
              for i, key in enumerate(self.ids)),
            *(Bound(f"position/{key}", F(self.held[i]),
                    tuple(F(s) if j == i else ZERO for j, s in enumerate(self.signs)), moves_none)
              for i, key in enumerate(self.ids)),
        )
        self.names = slice(4, 4 + self.n)
        self.positions = slice(4 + self.n, None)
        self.start = tuple(b.opening for b in self.bounds)
        self.sell_adjusted = tuple(
            b.opening + sum((d if locked else min(ZERO, d)) * n
                            for d, locked, n, s in zip(b.change, self.fixed, self.base_sizes, self.signs, strict=True)
                            if s < 0)
            for b in self.bounds
        )
        self.buy_effects = tuple(tuple((i, d) for i, (d, s) in enumerate(zip(b.change, self.signs, strict=True))
                                       if s > 0 and d < 0)
                                 for b in self.bounds)

    def buy_debits(self, prices):
        return tuple((1 + FEE) * p if s > 0 else ZERO for s, p in zip(self.signs, prices, strict=True))

    def price_bound(self, name, cap, indicator, strict=False):
        moves = tuple(-self.rho * sign(cap - w) for w in indicator)
        weights = tuple((cap - w) * r - w for w, r in zip(indicator, moves, strict=True))
        base = cap * self.state["nav"] + sum(z * p * h for z, p, h in zip(weights, self.mark, self.held, strict=True))
        costs = tuple(-cap * loss + z * p * s
                      for loss, z, p, s in zip(self.loss, weights, self.mark, self.signs, strict=True))
        return Bound(name, base, costs, moves, strict)

    def at(self, alpha):
        require(0 <= alpha <= 1, "Multiplier outside [0,1]")
        sizes = tuple(q * alpha.numerator // alpha.denominator if q > 0 else -q for q in self.original)
        scores = tuple(base + sum((d * sizes[i] for i, d in effects if sizes[i]), ZERO)
                       for base, effects in zip(self.sell_adjusted, self.buy_effects, strict=True))
        return Point(alpha, sizes, scores)

    def failures(self, values):
        return tuple(i for i, (b, x) in enumerate(zip(self.bounds, values, strict=True)) if not b.permits(x))

    def direct(self, signed, moves):
        """Post-trade accounting followed by a single revaluation, no sale proceeds in cash"""
        reserves = sum((1 + FEE) * q * l for q, l in zip(signed, self.limit, strict=True) if q > 0)
        buy_cost = sum((1 + FEE) * q * a for q, a in zip(signed, self.trade, strict=True) if q > 0)
        fee = FEE * sum(abs(q) * a for q, a in zip(signed, self.trade, strict=True))
        trading_loss = sum(q * (a - p) for q, a, p in zip(signed, self.trade, self.mark, strict=True))
        holdings = tuple(n + q for n, q in zip(self.held, signed, strict=True))
        prices = tuple(p * (1 + r) for p, r in zip(self.mark, moves, strict=True))
        values = tuple(q * p for q, p in zip(holdings, prices, strict=True))
        revaluation = sum(h * (a - p) for h, a, p in zip(holdings, prices, self.mark, strict=True))
        nav = self.state["nav"] - trading_loss - fee + revaluation
        cash_reserve = self.state["cash"] - reserves
        cash_fills = self.state["cash"] - buy_cost
        out = (cash_reserve, cash_fills, nav, PORT * nav - sum(values),
               *(NAME * nav - v for v in values), *holdings)
        return out, prices, fee, trading_loss, revaluation, sum(values)

    def witness(self, point, idx):
        bound = self.bounds[idx]
        unsigned = tuple(amount if locked or d < 0 else 0
                         for amount, locked, d in zip(point.sizes, self.fixed, bound.change, strict=True))
        signed = tuple(s * n for s, n in zip(self.signs, unsigned, strict=True))
        actual, prices, fee, trading_loss, revaluation, stock = self.direct(signed, bound.moves)
        require(all(h >= 0 for h in actual[self.positions]), "Endpoint contains a short position")
        require(actual[idx] == point.slack[idx], f"Endpoint witness did not reach {bound.name}")
        require(all(abs(r) <= self.rho for r in bound.moves), f"Invalid valuation moves in {bound.name}")
        return {
            "constraint": bound.name, "slack": actual[idx],
            "signed_execution": {k: q for k, q in zip(self.ids, signed, strict=True) if q},
            "valuation_prices": dict(zip(self.ids, prices, strict=True)),
            "settled_cash_after_buys": actual[1], "reserve_remaining_at_full_submission": point.slack[0],
            "nav_after_revaluation": actual[2], "stock_value_after_revaluation": stock,
            "commission": fee, "trade_price_loss_at_signal_marks": trading_loss,
            "valuation_change": revaluation,
        }

    def buy_sizes(self, point):
        return tuple(q if s > 0 else 0 for q, s in zip(point.sizes, self.signs, strict=True))

    def removed(self, point):
        before, remaining = tuple(max(q, 0) for q in self.original), self.buy_sizes(point)
        drop = tuple(q - rest for q, rest in zip(before, remaining, strict=True))
        return {
            "buy_lines_reduced": sum(q > 0 for q in drop),
            "buy_lines_removed": sum(q > 0 and not rest for q, rest in zip(drop, remaining, strict=True)),
            "buy_shares_removed": sum(drop),
            "nominal_removed_usd": sum(q * p for q, p in zip(drop, self.mark, strict=True)),
            "limit_reserve_preserved_usd": sum(q * p for q, p in zip(remaining, self.reserve_cost, strict=True)),
            "limit_reserve_released_usd": sum(q * p for q, p in zip(drop, self.reserve_cost, strict=True)),
        }


def bracket(box, points):
    """Find adjacent admissible/inadmissible cells in the exact right-continuous lattice"""
    require(points[0] == 0 and points[-1] == 1, "Missing multiplier endpoints")
    checks = []

    def probe(index):
        point = box.at(points[index])
        checks.append(point)
        return point

    zero = probe(0)
    if box.failures(zero.slack):
        return Frontier(zero, None, zero, tuple(checks))
    full = probe(len(points) - 1)
    if not box.failures(full.slack):
        return Frontier(zero, full, None, tuple(checks))
    left, right = 0, len(points) - 1
    last, first_bad = zero, full
    while left + 1 < right:
        middle = (left + right) // 2
        point = probe(middle)
        if box.failures(point.slack):
            right, first_bad = middle, point
        else:
            left, last = middle, point
    require(last.alpha == points[left] and first_bad.alpha == points[left + 1],
            "Nonadjacent first failure")
    return Frontier(zero, last, first_bad, tuple(checks))


def classify(box, frontier):
    if frontier.last is None:
        return "STOP"
    if frontier.first_bad is None:
        return "FULL"
    return "REDUCED" if any(box.buy_sizes(frontier.last)) else "ZERO_ONLY"


def cell(box, point, first_bad):
    left = max((F(q, original) for q, original in zip(point.sizes, box.original, strict=True)
                if original > 0), default=ZERO)
    upper = first_bad.alpha if first_bad is not None else F(1)
    closed = first_bad is None
    require(left <= point.alpha <= upper and (closed or point.alpha < upper) and
            box.at(left).sizes == point.sizes, "Inconsistent last multiplier cell")
    return left, upper, closed


def interval(left, right, closed):
    return f"[{left},{right}]" if closed else f"[{left},{right})"
