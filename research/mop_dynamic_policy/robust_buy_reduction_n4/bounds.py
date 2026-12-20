"""Exact endpoint bounds for independently filled integer orders"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction as F


FEE = F(3, 10_000)
RISKY = F(4, 5)
NAME = F(1, 10)
ZERO = F(0)
CRITERIA = ("strict", "no_deeper")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sign(qty):
    return int(qty > 0) - int(qty < 0)


@dataclass(frozen=True)
class Bound:
    name: str
    opening: F
    loss: tuple
    cap: bool = False

    def threshold(self, criterion):
        return min(ZERO, self.opening) if self.cap and criterion == "no_deeper" else ZERO

    def allows(self, slack, criterion):
        minimum = self.threshold(criterion)
        return slack > minimum if self.name == "nav" else slack >= minimum


@dataclass(frozen=True)
class Step:
    alpha: F
    sizes: tuple
    slack: tuple
    changed_buy_lines: int = 0


class Box:
    def __init__(self, state, mode):
        require(mode in ("mark", "limit"), "Unknown fixed execution price mode")
        self.state = state
        self.mode = mode
        self.rows = tuple(state["rows"])
        self.ids = tuple(r["key"] for r in self.rows)
        self.held = tuple(r["held"] for r in self.rows)
        self.mark = tuple(r["mark"] for r in self.rows)
        self.original = tuple(r["sent"] for r in self.rows)
        self.signs = tuple(map(sign, self.original))
        self.base_sizes = tuple(map(abs, self.original))
        self.prices = tuple(r["limit"] if mode == "limit" and r["sent"] else r["mark"] for r in self.rows)
        self.limit_prices = tuple(r["limit"] if r["sent"] else r["mark"] for r in self.rows)
        require(len(self.ids) == len(set(self.ids)) and self.ids == tuple(sorted(self.ids)) and self.ids,
                "Invalid original security ordering")
        require(all(p is not None and p > 0 for p in (*self.mark, *self.prices, *self.limit_prices)),
                "Missing positive price for a submitted row")
        self.n = len(self.rows)
        values = tuple(h * p for h, p in zip(self.held, self.mark, strict=True))
        self.unit_cost = tuple(FEE * a + direction * (a - p)
                               for a, p, direction in zip(self.prices, self.mark, self.signs, strict=True))
        self.cash_cost = tuple((1 + FEE) * a if s > 0 else ZERO
                               for a, s in zip(self.prices, self.signs, strict=True))
        stock_change = tuple(p * s for p, s in zip(self.mark, self.signs, strict=True))
        self.bounds = (
            Bound("cash", state["cash"], self.cash_cost),
            Bound("nav", state["nav"], self.unit_cost),
            Bound("risky", RISKY * state["nav"] - sum(values),
                  tuple(dx + RISKY * c for dx, c in zip(stock_change, self.unit_cost, strict=True)), True),
            *(Bound(f"name/{key}", NAME * state["nav"] - values[j],
                    tuple(NAME * c + (stock_change[i] if i == j else ZERO)
                          for i, c in enumerate(self.unit_cost)), True)
              for j, key in enumerate(self.ids)),
            *(Bound(f"short/{key}", F(self.held[j]),
                    tuple(F(-s) if i == j else ZERO for i, s in enumerate(self.signs)))
              for j, key in enumerate(self.ids)),
        )
        self.penalties = tuple(tuple(max(ZERO, loss) for loss in b.loss) for b in self.bounds)
        self.opening = tuple(b.opening for b in self.bounds)
        self.name_slice = slice(3, 3 + self.n)
        self.short_slice = slice(3 + self.n, None)

    def evaluate_sizes(self, sizes):
        return tuple(start - sum((k * c for k, c in zip(sizes, losses, strict=True) if k and c), ZERO)
                     for start, losses in zip(self.opening, self.penalties, strict=True))

    def failures(self, balances, criterion):
        return tuple(i for i, (b, x) in enumerate(zip(self.bounds, balances, strict=True))
                     if not b.allows(x, criterion))

    def fill_metrics(self, quantities):
        """Value a single signed execution vector at its supplied prices"""
        nav_loss = sum((d * (a - p) + FEE * abs(d) * a
                        for d, a, p in zip(quantities, self.prices, self.mark, strict=True)), ZERO)
        cash_spent = sum(((1 + FEE) * d * a for d, a in zip(quantities, self.prices, strict=True) if d > 0), ZERO)
        remaining = [h + d for h, d in zip(self.held, quantities, strict=True)]
        marked = [h * p for h, p in zip(remaining, self.mark, strict=True)]
        nav_after = self.state["nav"] - nav_loss
        cash_after = self.state["cash"] - cash_spent
        return (cash_after, nav_after, RISKY * nav_after - sum(marked),
                *(NAME * nav_after - value for value in marked), *remaining)

    def witness(self, step, idx, criterion):
        directions = self.bounds[idx].loss
        signed = tuple(s * amount if coeff > 0 else 0
                       for s, amount, coeff in zip(self.signs, step.sizes, directions, strict=True))
        metrics = self.fill_metrics(signed)
        require(metrics[idx] == step.slack[idx], f"Endpoint witness does not reach {self.bounds[idx].name}")
        fee = FEE * sum(abs(q) * p for q, p in zip(signed, self.prices, strict=True))
        return {
            "constraint": self.bounds[idx].name, "slack": metrics[idx],
            "required_slack": self.bounds[idx].threshold(criterion),
            "signed_execution": {key: qty for key, qty in zip(self.ids, signed, strict=True) if qty},
            "settled_cash_after_buys": metrics[0], "nav_after_execution": metrics[1],
            "total_stock_after": RISKY * metrics[1] - metrics[2],
            "commission_on_buys": FEE * sum(max(0, q) * a for q, a in zip(signed, self.prices, strict=True)),
            "commission_on_sales": FEE * sum(max(0, -q) * a for q, a in zip(signed, self.prices, strict=True)),
            "price_loss_at_frozen_marks": self.state["nav"] - metrics[1] - fee,
        }

    def steps(self):
        """Apply every distinct right-hand jump, including simultaneous additions"""
        changes = defaultdict(list)
        for i, q in enumerate(self.original):
            if q > 0:
                for k in range(1, q + 1):
                    changes[F(k, q)].append(i)
        changes.setdefault(F(1), [])
        sizes = tuple(max(0, -q) for q in self.original)
        scores = self.evaluate_sizes(sizes)
        yield Step(ZERO, sizes, scores)
        increments = tuple(tuple((i, c) for i, c in enumerate(column) if c)
                           for column in zip(*self.penalties, strict=True))
        for alpha, columns in sorted(changes.items()):
            new_sizes = list(sizes)
            new_scores = list(scores)
            for column in columns:
                new_sizes[column] += 1
                for i, loss in increments[column]:
                    new_scores[i] -= loss
            sizes, scores = tuple(new_sizes), tuple(new_scores)
            yield Step(alpha, sizes, scores, len(columns))

    def worst_name(self, slack, criterion):
        return min(range(3, 3 + self.n), key=lambda i: slack[i] - self.bounds[i].threshold(criterion))

    def buy_sizes(self, step):
        return tuple(q if s > 0 else 0 for q, s in zip(step.sizes, self.signs, strict=True))

    def removed(self, step):
        before, remaining = tuple(max(q, 0) for q in self.original), self.buy_sizes(step)
        drop = tuple(q - rest for q, rest in zip(before, remaining, strict=True))
        return {
            "buy_lines_reduced": sum(q > 0 for q in drop),
            "buy_lines_removed": sum(q > 0 and not rest for q, rest in zip(drop, remaining, strict=True)),
            "buy_shares_removed": sum(drop),
            "nominal_removed": sum(q * p for q, p in zip(drop, self.mark, strict=True)),
            "released_at_execution_prices": sum(q * c for q, c in zip(drop, self.cash_cost, strict=True)),
            "released_limit_reserve": (1 + FEE) * sum(q * p for q, p in zip(drop, self.limit_prices, strict=True)),
        }


def positions_at(case, quantities, mode):
    """Fixed-state arithmetic for source targets and complete submitted quantities"""
    rows = case["rows"]
    trade = [r["limit"] if mode == "limit" and r["sent"] else r["mark"] for r in rows]
    costs = [d * (a - r["mark"]) + FEE * abs(d) * a for d, a, r in zip(quantities, trade, rows, strict=True)]
    nav = case["nav"] - sum(costs)
    stocks = [(r["held"] + d) * r["mark"] for r, d in zip(rows, quantities, strict=True)]
    require(nav > 0 and min(stocks) >= 0, "Invalid source holding or NAV")
    return RISKY * nav - sum(stocks), [NAME * nav - x for x in stocks]
