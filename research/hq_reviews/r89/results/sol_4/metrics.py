"""Ошибки прогнозов на одних и тех же парах и точные ступени B минус H"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction

from data import KNOWN, NO_HORIZON, UNKNOWN, Observation
from sensitivity import COMMON, ONE_SIDE, Pair, ZERO, brier, model, side

CHANGE_DATE = ("2021", "2021-08-31")
GRID_BP = (0, 1, 10, 100)


def decimal(value: Fraction | None) -> str:
    return "" if value is None else format(value, ".12f")


def exact(value: Fraction | None) -> str:
    return "" if value is None else str(value)


@dataclass(frozen=True)
class Evaluation:
    gap: Fraction
    winner: str
    h: Fraction
    b: Fraction

    @property
    def delta(self) -> Fraction:
        return self.b - self.h


def evaluate(obs: Observation, gap: Fraction) -> Evaluation:
    winner = side(gap)
    return Evaluation(gap, winner, brier(obs.h, winner), brier(obs.b, winner))


def strictly_changed(first: str, second: str) -> bool:
    return first != second and "TIE" not in (first, second)


def move_to(before: str, after: str) -> str:
    if before == after:
        return "SAME"
    if before == "TIE":
        return "OUT_OF_TIE"
    return "INTO_TIE" if after == "TIE" else "FLIP"


@dataclass
class Day:
    statuses: Counter[str] = field(default_factory=Counter)
    changes: Counter[str] = field(default_factory=Counter)
    h_sum: Fraction = ZERO
    b_sum: Fraction = ZERO

    @property
    def known(self) -> int:
        return self.statuses[KNOWN]

    def count(self, obs: Observation, base: Evaluation | None, fee: Evaluation | None, actual: Evaluation | None):
        self.statuses[obs.status] += 1
        if actual is None:
            return
        assert base is not None and fee is not None
        self.h_sum += actual.h
        self.b_sum += actual.b
        self.changes["ORDER_" + move_to(fee.winner, actual.winner)] += 1
        self.changes["MODEL_" + move_to(model(fee.delta), model(actual.delta))] += 1
        if base.winner != actual.winner:
            self.changes["ORDER_CHANGED_VS_NO_COST"] += 1

    def mean(self) -> tuple[Fraction | None, Fraction | None]:
        return (self.h_sum / self.known, self.b_sum / self.known) if self.known else (None, None)


def score_fields(h: Fraction | None, b: Fraction | None) -> dict:
    delta = b - h if h is not None and b is not None else None
    return {
        "h_score": decimal(h), "b_score": decimal(b),
        "delta": decimal(delta), "delta_exact": exact(delta),
        "model_winner": model(delta) if delta is not None else "",
    }


def coverage_and_moves(status: Counter[str], moves: Counter[str]) -> dict:
    return {
        "known": status[KNOWN],
        "unknown": status[UNKNOWN],
        "no_horizon": status[NO_HORIZON],
        "order_flip_vs_fee": moves["ORDER_FLIP"],
        "order_into_tie": moves["ORDER_INTO_TIE"],
        "order_out_of_tie": moves["ORDER_OUT_OF_TIE"],
        "order_changed_vs_no_cost": moves["ORDER_CHANGED_VS_NO_COST"],
        "order_flip_fraction": decimal(Fraction(moves["ORDER_FLIP"], status[KNOWN]) if status[KNOWN] else None),
        "pair_model_flip_vs_fee": moves["MODEL_FLIP"],
        "pair_model_into_tie": moves["MODEL_INTO_TIE"],
        "pair_model_out_of_tie": moves["MODEL_OUT_OF_TIE"],
    }


def in_scope(day: tuple[str, str], scope: str) -> bool:
    if scope.endswith("_EXCL_CHANGE"):
        if day == CHANGE_DATE:
            return False
        scope = scope.removesuffix("_EXCL_CHANGE")
    return scope == "ALL" or scope == day[0]


def aggregate_rows(
    days: Mapping[tuple[tuple[str, str], str, int], Day],
    scenarios: tuple[tuple[str, int], ...],
    scopes: tuple[str, ...],
) -> Iterable[dict]:
    for scope in scopes:
        for mode, bp in scenarios:
            present = [v for (day, scen, shift), v in days.items()
                       if (scen, shift) == (mode, bp) and in_scope(day, scope)]
            full = [v for v in present if v.known == 120]
            with_known = [v for v in present if v.known]
            for weight, selected, counted in (
                ("DATE_EQUAL", present, with_known),
                ("PAIR_EQUAL", present, with_known),
                ("COMPLETE_DATES", full, full),
            ):
                totals = sum((v.statuses for v in selected), Counter())
                changes = sum((v.changes for v in selected), Counter())
                if not counted:
                    h = b = None
                elif weight == "PAIR_EQUAL":
                    h = sum((v.h_sum for v in counted), ZERO) / totals[KNOWN]
                    b = sum((v.b_sum for v in counted), ZERO) / totals[KNOWN]
                else:
                    h = sum((v.h_sum / v.known for v in counted), ZERO) / len(counted)
                    b = sum((v.b_sum / v.known for v in counted), ZERO) / len(counted)
                yield {
                    "scope": scope, "mode": mode, "shift_bp": bp, "weight": weight,
                    "dates_in_scope": len(present), "dates_scored": len(counted),
                    "full_dates_in_scope": len(full),
                    **coverage_and_moves(totals, changes), **score_fields(h, b),
                }


@dataclass(frozen=True)
class Step:
    shift: Fraction
    left: Fraction | None
    at: Fraction
    right: Fraction
    pairs: int


def _delta(obs: Observation, gap: Fraction) -> Fraction:
    outcome = side(gap)
    return brier(obs.b, outcome) - brier(obs.h, outcome)


def _jump(obs: Observation, pair: Pair, mode: str) -> tuple[Fraction, Fraction, Fraction] | None:
    root = pair.threshold(mode)
    if root.shift is None or root.reason == "ALL_EQUAL":
        return None
    left_s, s, right_s = pair.witness(mode, root)
    left = _delta(obs, pair.gap(mode, left_s)) if left_s is not None else _delta(obs, pair.gap_at_zero)
    tied = _delta(obs, pair.gap(mode, s))
    right = _delta(obs, pair.gap(mode, right_s))
    return s, tied - left, right - left


def exact_steps(records: list[Observation], mode: str) -> tuple[Fraction | None, list[Step]]:
    """Средняя по датам разность на всех точных порогах пар"""

    n = Counter(obs.key.day for obs in records if obs.comparison is not None)
    if not n:
        return None, []
    initial = ZERO
    events: dict[Fraction, list[tuple[Fraction, Fraction]]] = defaultdict(list)
    for obs in records:
        pair = obs.comparison
        if pair is None:
            continue
        weight = Fraction(1, n[obs.key.day] * len(n))
        initial += _delta(obs, pair.gap_at_zero) * weight
        event = _jump(obs, pair, mode)
        if event is not None:
            s, to_at, to_right = event
            events[s].append((to_at * weight, to_right * weight))
    delta, steps = initial, []
    for s, jumps in sorted(events.items()):
        at = delta + sum(tie for tie, _ in jumps)
        after = delta + sum(right for _, right in jumps)
        steps.append(Step(s, delta if s > 0 else None, at, after, len(jumps)))
        delta = after
    return initial, steps


def step_summary(initial: Fraction | None, steps: list[Step], cap: Fraction | None) -> dict:
    if initial is None:
        return {"status": "UNKNOWN", "baseline_delta": "", "baseline_model": ""}
    start_model = model(initial)
    first, first_position, witness = None, "", None
    closest = (abs(initial), ZERO, "AT", initial)
    pairs, boundaries = 0, 0
    for index, step in enumerate(steps):
        if cap is not None and step.shift > cap:
            break
        pairs += step.pairs
        boundaries += 1
        candidates = [("AT", step.at)]
        if cap is None or step.shift < cap:
            candidates.append(("RIGHT", step.right))
        for position, delta in candidates:
            closest = min(closest, (abs(delta), step.shift, position, delta))
            if first is None and strictly_changed(start_model, model(delta)):
                first, first_position = step, position
                if position == "AT":
                    witness = step.shift
                else:
                    next_shift = steps[index + 1].shift if index + 1 < len(steps) else Fraction(1)
                    upper = next_shift if cap is None else min(cap, next_shift)
                    witness = (step.shift + upper) / 2
    first_shift = first.shift if first else None
    return {
        "status": "OPPOSITE_MODEL" if first else "NO_STRICT_SWITCH",
        "baseline_delta": decimal(initial), "baseline_model": start_model,
        "pair_thresholds": pairs, "distinct_thresholds": boundaries,
        "first_bp": decimal(first_shift * 10_000 if first_shift is not None else None),
        "first_shift_exact": exact(first_shift), "first_position": first_position,
        "witness_shift_exact": exact(witness),
        "witness_bp": decimal(witness * 10_000 if witness is not None else None),
        "left_delta_exact": exact(first.left) if first else "",
        "left_delta": decimal(first.left) if first else "",
        "at_delta_exact": exact(first.at) if first else "",
        "at_delta": decimal(first.at) if first else "",
        "right_delta_exact": exact(first.right) if first else "",
        "right_delta": decimal(first.right) if first else "",
        "pairs_at_switch": first.pairs if first else "",
        "closest_bp": decimal(closest[1] * 10_000),
        "closest_shift_exact": exact(closest[1]),
        "closest_position": closest[2],
        "closest_delta": decimal(closest[3]), "closest_delta_exact": exact(closest[3]),
    }


def sweep_rows(records, scopes) -> Iterable[dict]:
    for scope in scopes:
        selected = [obs for obs in records if in_scope(obs.key.day, scope)]
        for mode in (COMMON, ONE_SIDE):
            initial, steps = exact_steps(selected, mode)
            for domain, cap in (("GRID_RANGE", Fraction(1, 100)), ("FULL_DOMAIN", None)):
                yield {"scope": scope, "mode": mode, "domain": domain, **step_summary(initial, steps, cap)}
