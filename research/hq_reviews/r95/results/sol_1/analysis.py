"""Годовые пары и вклад партий в границы оборота"""

from dataclasses import dataclass
from fractions import Fraction

from archive import Book, Issue, PAIRS, YEARS, reasons, status
from bounds import Difference, DRAWDOWN_LIMIT, TURNOVER_LIMIT, ZERO


INFLUENCE_RADIUS = Fraction(1, 20)
ASSUMPTIONS = (("INDEPENDENT", False), ("COMMON", True))


def subtract(left, right) -> Fraction | None:
    return None if left is None or right is None else left - right


@dataclass(frozen=True)
class Pair:
    left: Book
    right: Book
    model: Difference | None
    issues: tuple[Issue, ...]

    @property
    def year(self):
        return self.left.year

    @property
    def name(self):
        return f"{self.left.model}-{self.right.model}"

    @property
    def start_diff(self):
        return subtract(self.left.start_turn(), self.right.start_turn())

    @property
    def proxy_diff(self):
        return subtract(self.left.proxy_turn(), self.right.proxy_turn())

    @property
    def dd_diff(self):
        return self.left.dd.value - self.right.dd.value if self.left.dd and self.right.dd else None

    @property
    def status(self):
        return status(self.issues)

    @property
    def reason(self):
        return reasons(self.issues)

    @property
    def strict_status(self):
        values = {self.left.strict_status, self.right.strict_status}
        return "STOP" if "STOP" in values else "UNKNOWN" if "UNKNOWN" in values else "OK"

    @property
    def dd_pass(self):
        return None if self.dd_diff is None else self.dd_diff <= DRAWDOWN_LIMIT


def make_pairs(books: dict[tuple[str, str], Book]) -> list[Pair]:
    pairs = []
    for year in YEARS:
        for a, b in PAIRS:
            left, right = books[year, a], books[year, b]
            lpart, rpart = left.split(), right.split()
            issues = left.issues + right.issues
            model = Difference(lpart[0] - rpart[0], lpart[1], rpart[1]) if lpart is not None and rpart is not None else None
            if model is not None and model.proxy != subtract(left.proxy_turn(), right.proxy_turn()):
                issues += (Issue("STOP", f"{year}/{a}-{b} - не сошлись точные части оборота"),)
                model = None
            pairs.append(Pair(left, right, model, issues))
    return pairs


def lower_effect(weight: Fraction, e: Fraction, *, left: bool) -> Fraction:
    return weight * e / (1 + e if left else 1 - e)


def upper_effect(weight: Fraction, e: Fraction, *, left: bool) -> Fraction:
    return weight * e / (1 - e if left else 1 + e)


def largest_lower_sides(model: Difference, left: Fraction, right: Fraction) -> tuple[str, ...]:
    """Сравнить сильнейшие партии точно в минимальном положительном радиусе"""
    cross = (left - right) / (left + right) if left + right else ZERO
    if cross <= 0:
        return ("RIGHT",)
    if cross >= 1:
        return ("LEFT",)
    at_cross = model.band(cross).low
    if at_cross == TURNOVER_LIMIT:
        return "LEFT", "RIGHT"
    return ("LEFT",) if at_cross < TURNOVER_LIMIT else ("RIGHT",)


def influence(pair: Pair):
    if pair.model is None:
        return
    root = pair.model.possible().root
    positive = root is not None and root.high > 0
    maxima = {}
    for side, book in (("LEFT", pair.left), ("RIGHT", pair.right)):
        maxima[side] = max((batch.proxy_turn() for batch in book.batches if batch.fixed is False), default=ZERO)
    strongest = largest_lower_sides(pair.model, maxima["LEFT"], maxima["RIGHT"]) if positive else ()
    for side, book in (("LEFT", pair.left), ("RIGHT", pair.right)):
        left = side == "LEFT"
        for batch in book.batches:
            weight = ZERO if batch.fixed else batch.proxy_turn()
            scale = INFLUENCE_RADIUS
            top = not batch.fixed and weight == maxima[side] and weight > 0
            yield dict(year=pair.year, pair=pair.name, side=side, model=book.model, month=batch.month, execution=batch.execution,
                       gross_usd=batch.gross, pre_proxy_usd=batch.proxy, strict_base=int(batch.fixed),
                       uncertain_weight_q=weight, at_radius_q=scale, lower_drop_q=lower_effect(weight, scale, left=left),
                       upper_gain_q=upper_effect(weight, scale, left=left),
                       denominator_change_for_low_usd=(batch.proxy * scale * (1 if left else -1)) if not batch.fixed else ZERO,
                       largest_in_book=int(top), largest_at_possible_radius=int(top and side in strongest),
                       drop_at_possible_low_q=lower_effect(weight, root.low, left=left) if positive else None,
                       drop_at_possible_high_q=lower_effect(weight, root.high, left=left)
                       if positive and (left or root.high < 1) else None)
