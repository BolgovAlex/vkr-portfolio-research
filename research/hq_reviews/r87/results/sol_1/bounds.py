"""Точные границы разности двух оценок при фиксированном предыдущем NAV"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from collections.abc import Sequence


type DayKey = tuple[str, str, str]
type IssueKey = tuple[str, str, str, str]
METHODS = ("CANDIDATE", "MEAN5", "MED5", "PEERS", "PREV")
PRICE_SETS = ("ALL", "WITHOUT_CANDIDATE")
MODES = ("COMMON", "INDEPENDENT")
ISSUE_CAP = Fraction(1, 10)
TOTAL_CAP = Fraction(4, 5)
MAX_AT_CAP = int(TOTAL_CAP / ISSUE_CAP)
NOTIONAL_USD = 100_000
BP = 10_000


@dataclass(frozen=True)
class Case:
    key: IssueKey
    ordinal: int | None
    price_status: str
    prices: dict[str, Fraction]

    @property
    def previous(self) -> Fraction:
        return self.prices["PREV"]

    def methods(self, include_candidate: bool) -> tuple[str, ...]:
        return tuple(method for method in METHODS if method in self.prices
                     and (include_candidate or method != "CANDIDATE"))


def relative_bp(price: Fraction, previous: Fraction) -> Fraction:
    return BP * (price - previous) / previous


def dollars(account_bp: Fraction) -> Fraction:
    return account_bp * NOTIONAL_USD / BP


@dataclass(frozen=True)
class Move:
    case: Case
    before: str
    after: str

    @property
    def from_cents(self) -> Fraction:
        return self.case.prices[self.before]

    @property
    def to_cents(self) -> Fraction:
        return self.case.prices[self.after]

    @property
    def issue_bp(self) -> Fraction:
        return BP * (self.to_cents - self.from_cents) / self.case.previous


@dataclass(frozen=True)
class Term:
    move: Move
    weight: Fraction

    @property
    def contribution_bp(self) -> Fraction:
        return self.weight * self.move.issue_bp


@dataclass(frozen=True)
class Witness:
    terms: tuple[Term, ...]

    @property
    def bp(self) -> Fraction:
        return sum((term.contribution_bp for term in self.terms), start=Fraction(0))


@dataclass(frozen=True)
class Pair:
    before: str
    after: str
    forward: Witness
    reverse: Witness


@dataclass(frozen=True)
class Result:
    common_methods: tuple[str, ...]
    common: Witness
    independent: Witness
    pairs: tuple[Pair, ...]


@dataclass(frozen=True)
class Day:
    key: DayKey
    cases: tuple[Case, ...]
    full: Result
    without_candidate: Result

    def variants(self) -> tuple[Result, Result]:
        return self.full, self.without_candidate


def extreme_move(case: Case, include_candidate: bool) -> Move:
    methods = case.methods(include_candidate)
    low = min(methods, key=lambda method: (case.prices[method], method))
    high = min(methods, key=lambda method: (-case.prices[method], method))
    return Move(case, low, high)


def support(moves: Sequence[Move]) -> Witness:
    positive = sorted((move for move in moves if move.issue_bp > 0),
                      key=lambda move: (-move.issue_bp, move.case.key))
    at_cap = {move.case.key for move in positive[:MAX_AT_CAP]}
    return Witness(tuple(Term(move, ISSUE_CAP if move.case.key in at_cap else Fraction(0))
                         for move in moves))


def price_bounds(cases: tuple[Case, ...], include_candidate: bool) -> Result:
    if not cases:
        raise ValueError("пустой состав спорных выпусков")
    methods = tuple(method for method in METHODS
                    if all(method in case.methods(include_candidate) for case in cases))
    if "PREV" not in methods:
        raise ValueError("предыдущая цена нужна по каждому выпуску")
    pairs = tuple(
        Pair(before, after,
             support([Move(case, before, after) for case in cases]),
             support([Move(case, after, before) for case in cases]))
        for before, after in (list(combinations(methods, 2)) or [("PREV", "PREV")])
    )
    common = max((side for pair in pairs for side in (pair.forward, pair.reverse)),
                 key=lambda witness: witness.bp)
    independent = support([extreme_move(case, include_candidate) for case in cases])
    return Result(methods, common, independent, pairs)


def analyze(cases: Sequence[Case]) -> list[Day]:
    grouped: dict[DayKey, list[Case]] = {}
    for case in sorted(cases, key=lambda item: item.key):
        year, signal, date, _ = case.key
        grouped.setdefault((year, signal, date), []).append(case)
    days = []
    for key, group in grouped.items():
        issues = tuple(group)
        days.append(Day(key, issues, price_bounds(issues, True), price_bounds(issues, False)))
    return days
