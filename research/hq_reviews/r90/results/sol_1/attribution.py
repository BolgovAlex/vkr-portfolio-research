"""Условные доли, попарное тождество и границы по пропущенным исходам"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from inputs import ISSUES, MODELS, Account, Period, Position


PAIRS = ("B-H", "H-M", "B-M")
BP = 10_000
ZERO = Fraction(0)


def mean(values: Sequence[Fraction]) -> Fraction | None:
    return sum(values, start=ZERO) / len(values) if values else None


def subtract(a: Fraction | None, b: Fraction | None) -> Fraction | None:
    return a - b if a is not None and b is not None else None


def sign(value: Fraction) -> int:
    return int(value > 0) - int(value < 0)


def conditional_weight(q_over_nav: Fraction, entry: Fraction | None) -> Fraction | None:
    if q_over_nav == 0:
        return ZERO
    return q_over_nav * entry / 100 if entry is not None else None


@dataclass(frozen=True)
class Book:
    account: Account
    weights: tuple[Fraction | None, ...]
    stock_share: Fraction | None
    normalized: tuple[Fraction, ...] | None
    concentration: Fraction | None
    effective: Fraction | None
    support: frozenset[int]


def account_weights(period: Period, index: int) -> Book:
    account = period.accounts[index]
    weights = tuple(conditional_weight(Fraction(pos.quantities[index], 1) / account.nav_start, pos.entry_cents)
                    for pos in period.positions)
    known = tuple(weight for weight in weights if weight is not None)
    share = sum(known, start=ZERO) if len(known) == len(weights) else None
    normalized = tuple(weight / share for weight in known) if share is not None and share > 0 else None
    hhi = sum((x * x for x in normalized), start=ZERO) if normalized is not None else None
    effective = 1 / hhi if hhi is not None and hhi > 0 else None
    support = frozenset(pos.ordinal for pos in period.positions if pos.quantities[index] > 0)
    return Book(account, weights, share, normalized, hhi, effective, support)


@dataclass(frozen=True)
class Term:
    first: int
    second: int
    gap_d: Fraction | None
    gap_r: Fraction | None
    contribution: Fraction | None

    @property
    def order_label(self) -> str:
        a, b = self.gap_d, self.gap_r
        if a is None or b is None:
            return "UNKNOWN"
        if a == 0:
            return "BOTH_TIE" if b == 0 else "SHARE_TIE"
        if b == 0:
            return "RETURN_TIE"
        return "CORRECT" if a * b > 0 else "WRONG"


def grouped_terms(difference: Sequence[Fraction | None], positions: Sequence[Position], keep: tuple[int, ...],
                  *, save_terms: bool = True) -> tuple[tuple[Fraction | None, ...], tuple[Term, ...]]:
    coefficients: list[Fraction | None] = [ZERO] * len(positions)
    terms = []
    for i, j in combinations(keep, 2):
        gap_d = subtract(difference[i], difference[j])
        a, b = coefficients[i], coefficients[j]
        part = gap_d / ISSUES if gap_d is not None else None
        coefficients[i] = a + part if a is not None and part is not None else None
        coefficients[j] = subtract(b, part)
        if save_terms:
            gap_r = subtract(positions[i].outcome, positions[j].outcome)
            contribution = (ZERO if part == 0 or gap_r == 0
                            else part * gap_r if part is not None and gap_r is not None else None)
            terms.append(Term(i, j, gap_d, gap_r, contribution))
    if all(difference[i] is not None for i in keep):
        kept_d = [value for i in keep if (value := difference[i]) is not None]
        total = sum(kept_d, start=ZERO)
        expected = [ZERO] * len(positions)
        for i, value in zip(keep, kept_d, strict=True):
            expected[i] = (len(keep) * value - total) / ISSUES
        if coefficients != expected:
            raise ArithmeticError("несогласованное попарное тождество")
    return tuple(coefficients), tuple(terms)


@dataclass(frozen=True)
class Linear:
    value: Fraction | None
    low: Fraction | None
    high: Fraction | None
    domain: bool
    reason: str
    unresolved: tuple[str, ...]

    @property
    def certain_sign(self) -> int | None:
        if self.value is not None:
            return sign(self.value)
        if self.domain and self.low is not None and self.low > 0:
            return 1
        if self.domain and self.high is not None and self.high < 0:
            return -1
        return None


def linear(coefficients: Sequence[Fraction | None], positions: Sequence[Position]) -> Linear:
    fixed = shift = ZERO
    low_unbounded = high_unbounded = invalid = False
    missing, unknown_coefficient, no_domain = [], [], []
    for coefficient, row in zip(coefficients, positions, strict=True):
        if coefficient == 0 or row.outcome == 0:
            continue
        if coefficient is None:
            unknown_coefficient.append(row.security_id)
            invalid = True
        elif row.outcome is not None:
            fixed += coefficient * row.outcome
        else:
            missing.append(row.security_id)
            if not row.return_domain:
                no_domain.append(row.security_id)
                invalid = True
            shift -= coefficient
            low_unbounded |= coefficient < 0
            high_unbounded |= coefficient > 0
    if invalid:
        reason = "COEFFICIENT_UNKNOWN" if unknown_coefficient else "RETURN_DOMAIN_UNKNOWN"
        return Linear(None, None, None, False, reason, tuple(dict.fromkeys((*unknown_coefficient, *missing, *no_domain))))
    if not missing:
        return Linear(fixed, fixed, fixed, True, "", ())
    low = None if low_unbounded else fixed + shift
    high = None if high_unbounded else fixed + shift
    return Linear(None, low, high, True, "RETURN_UNKNOWN", tuple(missing))


@dataclass(frozen=True)
class Comparison:
    pair: str
    first: Book
    second: Book
    difference: tuple[Fraction | None, ...]
    coefficients: tuple[Fraction | None, ...]
    terms: tuple[Term, ...]
    selection: Linear
    exposure: Linear
    projection: Linear
    archive_gap: Fraction
    fee_gap: Fraction
    residual: Fraction | None
    support_jaccard: Fraction | None
    allocation_tv: Fraction | None

    @property
    def share_gap(self) -> Fraction | None:
        known = [value for value in self.difference if value is not None]
        return sum(known, start=ZERO) if len(known) == len(self.difference) else None


def compare(period: Period, books: tuple[Book, ...], pair: str) -> Comparison:
    i, j = (MODELS.index(code) for code in pair.split("-"))
    first, second = books[i], books[j]
    a, b = first.account, second.account
    difference = tuple(conditional_weight(pos.quantities[i] / a.nav_start - pos.quantities[j] / b.nav_start,
                                          pos.entry_cents) for pos in period.positions)
    if any(d is not None and x is not None and y is not None and d != x - y
           for d, x, y in zip(difference, first.weights, second.weights, strict=True)):
        raise ArithmeticError("расходятся способы расчета разности долей")
    keep = tuple(range(len(period.positions)))
    coefficients, terms = grouped_terms(difference, period.positions, keep)
    selection = selection_value(coefficients, period.positions, keep)
    tv = (sum((abs(x - y) for x, y in zip(first.normalized, second.normalized, strict=True)), start=ZERO) / 2
          if first.normalized is not None and second.normalized is not None else None)
    union = first.support | second.support
    jaccard = Fraction(len(first.support & second.support), len(union)) if union else None
    known_d = tuple(value for value in difference if value is not None)
    exposure_coeff = sum(known_d, start=ZERO) / ISSUES if len(known_d) == len(difference) else None
    exposure = linear((exposure_coeff,) * len(difference), period.positions)
    projection = linear(difference, period.positions)
    s, e, g = selection.value, exposure.value, projection.value
    if s is not None and e is not None and g is not None and s + e != g:
        raise ArithmeticError("вклад выбора и экспозиции расходится с прямой проекцией")
    if all(term.contribution is not None for term in terms):
        if selection.value != sum((term.contribution for term in terms if term.contribution is not None), start=ZERO):
            raise ArithmeticError("сумма известных пар расходится с группировкой")
    archive = a.nav_end / a.nav_start - b.nav_end / b.nav_start
    fee = a.exit_fee / a.nav_start - b.exit_fee / b.nav_start
    residual = archive + fee - g if g is not None else None
    return Comparison(pair, first, second, difference, coefficients, terms, selection, exposure, projection, archive, fee,
                      residual, jaccard, tv)


@dataclass(frozen=True)
class Study:
    period: Period
    books: tuple[Book, ...]
    comparisons: tuple[Comparison, ...]


def analyze(periods: Sequence[Period]) -> list[Study]:
    result = []
    for period in periods:
        books = tuple(account_weights(period, index) for index in range(len(MODELS)))
        result.append(Study(period, books, tuple(compare(period, books, pair) for pair in PAIRS)))
    return result


def delete_issue(comparison: Comparison, positions: tuple[Position, ...], issue: int) -> Linear:
    retained = tuple(i for i in range(len(positions)) if i != issue)
    coefficients, _ = grouped_terms(comparison.difference, positions, retained, save_terms=False)
    return selection_value(coefficients, positions, retained)


def selection_value(coefficients: Sequence[Fraction | None], positions: Sequence[Position],
                    retained: tuple[int, ...]) -> Linear:
    outcomes = {positions[i].outcome for i in retained}
    if len(outcomes) == 1 and None not in outcomes:
        return Linear(ZERO, ZERO, ZERO, True, "", ())
    return linear(coefficients, positions)
