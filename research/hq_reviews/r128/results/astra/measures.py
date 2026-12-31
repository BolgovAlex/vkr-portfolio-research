"""Знаменатели старта и точные границы на множестве завершенных примеров"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction


SCREENS = ("members", "eight", "full", "identified", "eight_id", "full_id")
SERIES = ("snapshot", "consensus")
CASES = ("positive", "zero", "negative", "missing", "conflict")


def screens(row):
    yield "members"
    if row["eight"]:
        yield "eight"
    if row["full"]:
        yield "full"
    if row["identified"]:
        yield "identified"
        if row["eight"]:
            yield "eight_id"
        if row["full"]:
            yield "full_id"


def _case(x):
    if x is None:
        return "missing"
    if x == 0:
        return "zero"
    return "positive" if x > 0 else "negative"


def tally(rows, labels):
    """Единственное наблюдение на метку, с сохранением группы выбывших"""
    if rows.keys() != labels.keys():
        raise ValueError("Разные составы старта")
    counts = Counter()
    for ticker, label in labels.items():
        snapshot = _case(rows[ticker]["versions"]["snapshot"])
        agreed = "conflict" if label["known"] and label["sign"] is None else _case(label["sign"])
        for screen in screens(label):
            counts["snapshot", screen, label["leaving"], snapshot] += 1
            counts["consensus", screen, label["leaving"], agreed] += 1
    return counts


def collect(parts):
    total = Counter()
    for part in parts:
        total.update(part)
    return total


def ratio(a, b):
    return str(Fraction(a, b)) if b else None


@dataclass(frozen=True, slots=True)
class Sample:
    positive: int
    zero: int
    negative: int
    missing: int
    conflict: int

    @property
    def known(self):
        return self.positive + self.zero + self.negative

    @property
    def n(self):
        return self.known + self.missing + self.conflict

    @property
    def status(self):
        if self.positive * 2 > self.n:
            return "ABOVE"
        if (self.negative + self.zero) * 2 > self.n:
            return "BELOW"
        if self.n and self.known == self.n:
            return "EQUAL"
        return "UNKNOWN"

    @property
    def strict(self):
        return self.status in ("ABOVE", "BELOW")

    def record(self, prefix=""):
        data = dict(n=self.n, usable=self.known, positive=self.positive, zero=self.zero,
                    negative=self.negative, missing=self.missing, conflict=self.conflict,
                    lower=ratio(self.positive, self.n),
                    upper=ratio(self.positive + self.missing + self.conflict, self.n),
                    status=self.status)
        return {prefix + k: v for k, v in data.items()}

    def repair(self, available):
        """Сколько ответов одного направления достаточно даже при свободном остатке"""
        if not 0 <= available <= self.missing:
            raise ValueError("Бюджет восстановления выходит за число пропусков")
        need_above = max(0, self.n // 2 + 1 - self.positive)
        need_below = max(0, self.n // 2 + 1 - self.negative - self.zero)
        return dict(available=available, possible_usable=self.known + available,
                    need_positive=need_above, need_nonpositive=need_below,
                    above_possible=int(need_above <= available),
                    below_possible=int(need_below <= available))


def sample(counts, source, screen, leaving=None):
    flags = (False, True) if leaving is None else (leaving,)
    return Sample(*(sum(counts[source, screen, flag, case] for flag in flags) for case in CASES))


def describe(counts, source, screen):
    fixed = sample(counts, source, screen)
    stay = sample(counts, source, screen, False)
    left = sample(counts, source, screen, True)
    return {
        **fixed.record(), **stay.record("stay_"), **left.record("exit_"),
        "status_changed": int(fixed.status != stay.status),
        "strict_gained": int(not fixed.strict and stay.strict),
        "strict_lost": int(fixed.strict and not stay.strict),
        "reversed": int(fixed.strict and stay.strict and fixed.status != stay.status),
    }
