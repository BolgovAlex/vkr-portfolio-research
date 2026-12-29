"""Оценка направлений, конфликтов и исключения одного выпуска"""

from dataclasses import dataclass
from fractions import Fraction

from inputs import YEARS, ObservedDay, Pair
from order import CONTRASTS, CRITERIA, MODELS, DayKey, sign


CHANGE_DATE = "2021-08-31"
WEIGHTINGS = ("DATE_EQUAL", "PAIR_EQUAL", "COMPLETE_DATES")
PANELS = ("ALL_SIGNALS", "WITHOUT_2021_08_31")
COHORTS = (*YEARS, "ALL")
BP = 10_000


def mean(values: list[Fraction]) -> Fraction | None:
    return sum(values, start=Fraction(0)) / len(values) if values else None


def pair_kind(probability: int, average: int) -> str:
    if probability == 0:
        return "BOTH_TIE" if average == 0 else "PROBABILITY_TIE"
    if average == 0:
        return "MEAN_TIE"
    return "STRICT_AGREEMENT" if probability == average else "STRICT_CONFLICT"


def return_delta(pair: Pair, model: int) -> Fraction | None:
    a, b = pair.returns
    if a is None or b is None:
        return None
    directions = pair.forecast.directions
    return BP * (directions[model] - directions[model + 2]) * (a - b) / 2


@dataclass(frozen=True)
class Counts:
    known: int = 0
    correct: int = 0
    wrong: int = 0
    prediction_ties: int = 0
    outcome_ties: int = 0
    both_ties: int = 0

    def __add__(self, other: "Counts") -> "Counts":
        return Counts(self.known + other.known, self.correct + other.correct, self.wrong + other.wrong,
                      self.prediction_ties + other.prediction_ties, self.outcome_ties + other.outcome_ties,
                      self.both_ties + other.both_ties)

    @property
    def score_twice(self) -> int:
        return self.known + self.correct - self.wrong

    def fraction(self, metric: str) -> Fraction | None:
        if self.known == 0:
            return None
        if metric == "accuracy":
            return Fraction(self.score_twice, 2 * self.known)
        return Fraction(getattr(self, metric), self.known)


@dataclass(frozen=True)
class DayScores:
    key: DayKey
    total: int
    complete_horizon: bool
    forecast_ties: tuple[int, ...]
    counts: tuple[Counts, ...]

    @property
    def known(self) -> int:
        return self.counts[0].known


def score_day(day: ObservedDay, removed: str | None = None) -> DayScores:
    issued = known = outcome_ties = 0
    ties, both, correct, wrong, forecast_ties = ([0] * len(CRITERIA) for _ in range(5))
    for pair in day.pairs:
        if removed is not None and removed in pair.forecast.key[4:6]:
            continue
        issued += 1
        outcome = pair.actual
        if outcome is not None:
            known += 1
            outcome_ties += outcome == 0
        for i, decision in enumerate(pair.forecast.directions):
            forecast_ties[i] += decision == 0
            if outcome is not None:
                ties[i] += decision == 0
                both[i] += decision == 0 and outcome == 0
                correct[i] += decision * outcome > 0
                wrong[i] += decision * outcome < 0
    counts = tuple(Counts(known, correct[i], wrong[i], ties[i], outcome_ties, both[i]) for i in range(len(CRITERIA)))
    return DayScores(day.forecast.key, issued, day.complete_horizon, tuple(forecast_ties), counts)


def subset(keys, year: str, panel: str = "ALL_SIGNALS"):
    return [row for row in keys if (year == "ALL" or row.key[0] == year)
            and (panel == "ALL_SIGNALS" or row.key[1] != CHANGE_DATE)]


def accuracy(items: list[DayScores], index: int, weighting: str, metric: str = "accuracy") -> Fraction | None:
    selected = [day.counts[index] for day in items if day.known
                and (weighting != "COMPLETE_DATES" or day.known == day.total)]
    if weighting == "PAIR_EQUAL":
        return sum(selected, start=Counts()).fraction(metric)
    return mean([value for counts in selected if (value := counts.fraction(metric)) is not None])


@dataclass(frozen=True)
class ReturnCounts:
    key: DayKey
    model: str
    scope: str
    total: int
    known: int
    unknown: int
    no_horizon: int
    weight_eligible: bool
    yes: int
    no: int
    equal: int
    positive_gain: Fraction
    negative_gain: Fraction

    @property
    def gain(self) -> Fraction:
        return self.positive_gain + self.negative_gain


def return_days(days: list[ObservedDay]) -> list[ReturnCounts]:
    records = []
    for day in days:
        complete = all(pair.actual is not None for pair in day.pairs)
        for index, model in enumerate(MODELS):
            for scope in ("ALL_PAIRS", "STRICT_CONFLICT"):
                matching = []
                for pair in day.pairs:
                    d = pair.forecast.directions
                    if scope == "ALL_PAIRS" or pair_kind(d[index], d[index + 2]) == scope:
                        matching.append(pair)
                deltas = [delta for pair in matching if (delta := return_delta(pair, index)) is not None]
                records.append(ReturnCounts(day.forecast.key, model, scope, len(matching), len(deltas),
                                            sum(pair.status == "UNKNOWN" for pair in matching),
                                            sum(pair.status == "NO_HORIZON" for pair in matching), complete,
                                            sum(delta > 0 for delta in deltas), sum(delta < 0 for delta in deltas),
                                            sum(delta == 0 for delta in deltas),
                                            sum((delta for delta in deltas if delta > 0), start=Fraction(0)),
                                            sum((delta for delta in deltas if delta < 0), start=Fraction(0))))
    return records


def average_return(rows: list[ReturnCounts], weighting: str, component: str = "gain") -> tuple[Fraction | None, list[ReturnCounts]]:
    selected = [row for row in rows if row.known and (weighting != "COMPLETE_DATES" or row.weight_eligible)]
    if weighting == "PAIR_EQUAL" and selected:
        return sum((getattr(row, component) for row in selected), start=Fraction(0)) / sum(row.known for row in selected), selected
    return mean([getattr(row, component) / row.known for row in selected]), selected


@dataclass(frozen=True)
class Deletion:
    year: str
    security_id: str
    forecast_dates_removed_from: int
    pairs_removed: int
    known_pairs_removed: int
    dates_after: int
    differences: tuple[tuple[Fraction | None, Fraction | None], ...]


def deletions(days: list[ObservedDay], scores: list[DayScores]) -> list[Deletion]:
    seen = {sid: {day.forecast.key for day in days if sid in day.forecast.securities}
            for sid in sorted({sid for day in days for sid in day.forecast.securities})}
    original = {key: subset(scores, key) for key in COHORTS}
    expected = {key: [accuracy(rows, i, "DATE_EQUAL") for i in range(len(CRITERIA))] for key, rows in original.items()}
    answer = []
    for sid, affected in seen.items():
        removed = [score_day(day, sid) if day.forecast.key in affected else before
                   for day, before in zip(days, scores, strict=True)]
        for year in COHORTS:
            affected_dates = sum(year == "ALL" or key[0] == year for key in affected)
            if not affected_dates:
                continue
            selected = subset(removed, year)
            old, new = expected[year], [accuracy(selected, i, "DATE_EQUAL") for i in range(len(CRITERIA))]
            differences = tuple((signed_gap(old[a], old[b]), signed_gap(new[a], new[b])) for _, a, b in CONTRASTS)
            answer.append(Deletion(year, sid, affected_dates,
                                   sum(before.total - after.total for before, after in zip(original[year], selected, strict=True)),
                                   sum(before.known - after.known for before, after in zip(original[year], selected, strict=True)),
                                   sum(day.known > 0 for day in selected), differences))
    return sorted(answer, key=lambda row: (row.year, row.security_id))


def signed_gap(a: Fraction | None, b: Fraction | None) -> Fraction | None:
    return a - b if a is not None and b is not None else None


def ordering_change(before: Fraction | None, after: Fraction | None) -> str:
    if before is None or after is None:
        return "UNKNOWN"
    return "SAME" if sign(before) == sign(after) else "TIE" if after == 0 else "DIFFERENT"
