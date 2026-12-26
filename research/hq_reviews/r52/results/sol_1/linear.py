"""Линейные запасы до норм и точные неблагоприятные заполнения"""

from dataclasses import dataclass
from fractions import Fraction

from .inputs import MODELS


@dataclass(frozen=True)
class Claim:
    model: str
    rule: str
    price_key: str | None
    denominator: int
    constant: int
    coefficients: dict[str, int]
    saved: int

    @property
    def label(self):
        return f"{self.model}:{self.price_key or self.rule}"

    @property
    def orientation(self):
        return 1 if self.saved >= 0 else -1

    @property
    def threshold(self):
        return int(self.saved < 0)

    @property
    def saved_status(self):
        return "PASS" if self.saved >= 0 else "VIOLATION"

    def margin(self, values):
        return self.constant + sum(self.coefficients[name] * value for name, value in values.items())


@dataclass(frozen=True)
class Need:
    label: str
    budget: int
    losses: dict[str, int | None]

    def worst(self, fixed):
        loss = 0
        for key, damage in self.losses.items():
            if key in fixed:
                continue
            if damage is None:
                return None
            loss += damage
        return self.budget - loss


def concentration_claims(keys, forms):
    conditions = {model: [] for model in MODELS}
    for model in MODELS:
        form = forms[model, "FULL"]
        equity = sum(form.coefficients[name] * key.actual for name, key in keys.items() if key.price)
        conditions[model].append(Claim(
            model, "EQUITY_80", None, 5, 4 * form.constant,
            {name: coefficient * (-1 if keys[name].price else 4) for name, coefficient in form.coefficients.items()},
            4 * form.known - 5 * equity,
        ))
        for name, key in keys.items():
            if key.price:
                coefficients = dict(form.coefficients)
                coefficients[name] *= -9
                saved = form.known - 10 * form.coefficients[name] * key.actual
                conditions[model].append(Claim(model, "ISSUE_10", name, 10, form.constant, coefficients, saved))
    return conditions


def edges(key, mode):
    return (0, None) if key.price and mode == "OPEN" else (key.low, key.high)


def need_for(claim, keys, mode, candidates):
    damages = {}
    for name in candidates:
        key = keys[name]
        coefficient = claim.orientation * claim.coefficients[name]
        lower, upper = edges(key, mode)
        if coefficient < 0 and upper is None:
            damages[name] = None
        else:
            adverse = upper if coefficient < 0 and upper is not None else lower
            damages[name] = coefficient * (key.actual - adverse)
    return Need(claim.label, abs(claim.saved) - claim.threshold, damages)


def adverse_example(claim, keys, mode, unfixed):
    values = {name: key.actual for name, key in keys.items()}
    unbounded = []
    for name in sorted(unfixed):
        coefficient = claim.orientation * claim.coefficients[name]
        lower, upper = edges(keys[name], mode)
        if coefficient < 0 and upper is None:
            unbounded.append(name)
        elif coefficient != 0:
            values[name] = lower if coefficient > 0 else upper
    if unbounded:
        name = unbounded[0]
        coefficient = abs(claim.coefficients[name])
        surplus = claim.orientation * claim.margin(values) - claim.threshold
        values[name] += max(0, surplus // coefficient + 1)
    margin = claim.margin(values)
    assert claim.orientation * margin < claim.threshold
    changed = {name: value for name, value in values.items() if value != keys[name].actual}
    return Fraction(margin, claim.denominator), changed, bool(unbounded)


def valuation_range(form, keys, mode, fixed):
    low, high = form.known, form.known
    for name, coefficient in form.coefficients.items():
        if coefficient == 0 or name in fixed:
            continue
        key = keys[name]
        lower, upper = edges(key, mode)
        low += coefficient * (lower - key.actual)
        high = None if upper is None or high is None else high + coefficient * (upper - key.actual)
    return low, high
