"""Направления и парный порядок, вычисляемые только по прогнозу"""

from dataclasses import dataclass, field
from fractions import Fraction
from itertools import combinations


type DayKey = tuple[str, str]
type PairKey = tuple[str, str, int, int, str, str]
CRITERIA = ("H_PROBABILITY", "B_PROBABILITY", "H_MEAN", "B_MEAN")
CONTRASTS = (("B_PROBABILITY_MINUS_H_PROBABILITY", 1, 0), ("B_MEAN_MINUS_H_MEAN", 3, 2),
             ("H_PROBABILITY_MINUS_H_MEAN", 0, 2), ("B_PROBABILITY_MINUS_B_MEAN", 1, 3))
MODELS = ("H", "B")
LABEL = {-1: "J", 0: "TIE", 1: "I"}
SIGN = {label: sign for sign, label in LABEL.items()}
HALF_NUMERATOR = 60
DENOMINATOR = 120


def sign(value: Fraction | int) -> int:
    return int(value > 0) - int(value < 0)


@dataclass(frozen=True)
class Forecast:
    key: PairKey
    counts: tuple[int, int]
    means: tuple[Fraction, Fraction]
    scenario_ties: tuple[int, int]
    directions: tuple[int, int, int, int] = field(init=False)

    def __post_init__(self) -> None:
        h, b = self.counts
        h_mean, b_mean = self.means
        directions = (sign(h - HALF_NUMERATOR), sign(b - HALF_NUMERATOR), sign(h_mean), sign(b_mean))
        object.__setattr__(self, "directions", directions)


@dataclass(frozen=True)
class ForecastDay:
    key: DayKey
    securities: tuple[str, ...]
    pairs: tuple[Forecast, ...]


@dataclass(frozen=True)
class Cycle:
    order: tuple[int, int, int]
    wins: tuple[int, int, int]

    @property
    def margin(self) -> int:
        return min(self.wins) - HALF_NUMERATOR


@dataclass(frozen=True)
class Graph:
    day: ForecastDay
    model: str
    triples: int
    strict_cycles: int
    with_tie: int
    strict_transitive: int
    winner: int | None
    max_mean: tuple[int, ...]
    strongest: Cycle | None


def model_graph(day: ForecastDay, model: int) -> Graph:
    ordinals = tuple(range(1, len(day.securities) + 1))
    probability = {}
    means = {1: Fraction(0)}
    for pair in day.pairs:
        i, j = pair.key[2:4]
        probability[i, j] = pair.counts[model]
        probability[j, i] = DENOMINATOR - pair.counts[model]
        if i == 1:
            means[j] = -pair.means[model]
    for pair in day.pairs:
        i, j = pair.key[2:4]
        if means[i] - means[j] != pair.means[model]:
            raise ValueError(f"{day.key[1]} {MODELS[model]} - разности средних противоречат одному порядку")

    cycles = ties = transitive = 0
    strongest = None
    for i, j, k in combinations(ordinals, 3):
        ahead = (probability[i, j], probability[j, k], probability[k, i])
        if not DENOMINATOR <= sum(ahead) <= 2 * DENOMINATOR:
            raise ValueError(f"{day.key[1]} {MODELS[model]} - вероятности тройки несовместимы с общим порядком сценария")
        if HALF_NUMERATOR in ahead:
            ties += 1
            continue
        cycle = None
        if min(ahead) > HALF_NUMERATOR:
            cycle = Cycle((i, j, k), ahead)
        elif max(ahead) < HALF_NUMERATOR:
            cycle = Cycle((i, k, j), (probability[i, k], probability[k, j], probability[j, i]))
        if cycle is None:
            transitive += 1
        else:
            cycles += 1
            if strongest is None or cycle.margin > strongest.margin:
                strongest = cycle
    winners = [i for i in ordinals if all(i == j or probability[i, j] > HALF_NUMERATOR for j in ordinals)]
    maximum = max(means.values())
    top_mean = tuple(i for i in ordinals if means[i] == maximum)
    return Graph(day, MODELS[model], cycles + ties + transitive, cycles, ties, transitive,
                 winners[0] if winners else None, top_mean, strongest)


def build_graphs(days: list[ForecastDay]) -> list[Graph]:
    return [model_graph(day, index) for day in days for index in range(len(MODELS))]
