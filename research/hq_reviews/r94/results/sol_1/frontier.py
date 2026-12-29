"""Доминирование и полное разбиение плоскости двух верхних ограничений"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import product

from metrics import Book, Issue, issue_status


CRITERIA = ("G", "D", "T")
ZERO = Fraction(0)


def dd_value(book: Book) -> Fraction | None:
    return book.dd.value if book.dd else None


def comparison(left: Book, right: Book) -> dict[str, int | None]:
    # Меняем местами стороны для затрат, чтобы плюс всегда означал преимущество левой книги
    favorable = ((left.growth, right.growth), (dd_value(right), dd_value(left)),
                 (right.turnover, left.turnover))
    return {key: None if a is None or b is None else int(a > b) - int(a < b)
            for key, (a, b) in zip(CRITERIA, favorable, strict=True)}


def relation(signs: dict[str, int | None], criteria=CRITERIA) -> str:
    active = {signs[name] for name in criteria}
    if None in active:
        return ""
    if active == {0}:
        return "EQUAL"
    if {-1, 1} <= active:
        return "TRADEOFF"
    return "LEFT" if 1 in active else "RIGHT"


def common_span(books: list[Book]) -> tuple[str, str, Issue | None]:
    spans = {book.span for book in books if all(book.span)}
    if len(spans) > 1:
        return "", "", Issue("STOP", "границы окна между книгами расходятся")
    if not spans:
        return "", "", Issue("UNKNOWN", "границы окна отсутствуют")
    start, end = next(iter(spans))
    return start, end, None


@dataclass(frozen=True)
class Choice:
    eligible: tuple[str, ...]
    leaders: tuple[str, ...]


def select(books: list[Book], d: Fraction | None, t: Fraction | None) -> Choice:
    feasible = [book for book in books if (d is None or dd_value(book) <= d)
                and (t is None or book.turnover <= t)]
    best = max((book.growth for book in feasible), default=None)
    return Choice(tuple(book.model for book in feasible), tuple(book.model for book in feasible if book.growth == best))


@dataclass(frozen=True)
class Band:
    lower: Fraction
    upper: Fraction | None


def bands(thresholds: list[Fraction]) -> tuple[Band, ...]:
    levels = sorted({ZERO, *thresholds})
    return tuple(Band(low, high) for low, high in zip(levels, [*levels[1:], None], strict=True))


@dataclass(frozen=True)
class Cell:
    d: Band
    t: Band
    joint: Choice
    d_only: Choice
    t_only: Choice

    @property
    def differs_from_both(self) -> bool:
        return self.joint.leaders not in (self.d_only.leaders, self.t_only.leaders)


@dataclass(frozen=True)
class Witness:
    model: str
    own_d: Fraction
    own_t: Fraction
    corner: Choice
    blockers: tuple[str, ...]
    dominators: tuple[str, ...]

    @property
    def can_lead(self) -> bool:
        return not self.blockers


@dataclass(frozen=True)
class Frontier:
    start: str
    end: str
    issues: tuple[Issue, ...]
    baseline: Choice | None = None
    d_axis: tuple[tuple[Band, Choice], ...] = ()
    t_axis: tuple[tuple[Band, Choice], ...] = ()
    cells: tuple[Cell, ...] = ()
    witnesses: tuple[Witness, ...] = ()

    @property
    def status(self) -> str:
        return issue_status(self.issues)

    @property
    def nondominated(self) -> tuple[str, ...]:
        return tuple(witness.model for witness in self.witnesses if not witness.dominators)

    @property
    def joint_only_leaders(self) -> tuple[str, ...]:
        one_axis = {model for _, choice in self.d_axis + self.t_axis for model in choice.leaders}
        return tuple(witness.model for witness in self.witnesses if witness.can_lead and witness.model not in one_axis)


def frontier(books: list[Book]) -> Frontier:
    start, end, mismatch = common_span(books)
    issues = [issue for book in books for issue in book.issues]
    if mismatch:
        issues.append(mismatch)
    if any(book.growth is None or book.dd is None or book.turnover is None for book in books) and not issues:
        issues.append(Issue("UNKNOWN", "нет полного набора G, D, T"))
    if issues:
        return Frontier(start, end, tuple(issues))

    d_axis = tuple((d, select(books, d.lower, None)) for d in bands([dd_value(book) for book in books]))
    t_axis = tuple((t, select(books, None, t.lower)) for t in bands([book.turnover for book in books]))
    cells = tuple(Cell(d, t, select(books, d.lower, t.lower), by_d, by_t)
                  for (d, by_d), (t, by_t) in product(d_axis, t_axis))
    witnesses = []
    for book in books:
        d, t = dd_value(book), book.turnover
        at_corner = select(books, d, t)
        blockers = tuple(other.model for other in books if other.model in at_corner.eligible and other.growth > book.growth)
        dominators = tuple(other.model for other in books if other.model != book.model
                           and relation(comparison(other, book)) == "LEFT")
        witnesses.append(Witness(book.model, d, t, at_corner, blockers, dominators))
    return Frontier(start, end, (), select(books, None, None), d_axis, t_axis, cells, tuple(witnesses))
