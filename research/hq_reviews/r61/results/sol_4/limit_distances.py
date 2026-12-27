"""Расстояния до фиксированных лимитов по известным ценам исполнения"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor


STRESS_BP = (0, 1, 5, 10, 25)
SIDES = ("buy", "sell")
COHORTS = ("ALL", "ACTIVE", "OLD")
BP = 10_000


@dataclass(frozen=True)
class Distance:
    price: int | None
    limit: int | None
    unrounded_limit: Fraction | None
    sign: int

    @property
    def cents(self):
        if self.price is None or self.limit is None:
            return None
        return self.sign * (self.limit - self.price)

    @property
    def rounding_penalty(self):
        if self.limit is None or self.unrounded_limit is None:
            return None
        return self.sign * (self.unrounded_limit - self.limit)

    @property
    def bp(self):
        margin = self.cents
        if margin is None or self.price is None:
            return None
        return Fraction(BP * margin, self.price)

    @property
    def unrounded_bp(self):
        margin = self.cents
        penalty = self.rounding_penalty
        if margin is None or penalty is None or self.price is None:
            return None
        return (margin + penalty) * BP / self.price

    def outcome(self, adverse_bp=0, *, unrounded=False):
        margin = self.cents
        if margin is None or self.price is None:
            return "UNKNOWN"
        if unrounded:
            penalty = self.rounding_penalty
            if penalty is None:
                return "UNKNOWN"
            margin += penalty
        return "PASS" if Fraction(adverse_bp * self.price, BP) <= margin else "LIMIT_FAIL"


def optional_integer(row, field, key):
    value = row.get(field)
    if value in ("", None):
        return None
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"{key}/{field}: ожидалось целое число") from error


def first_failing_whole(margin):
    if margin is None:
        return None
    return max(0, margin // 1 + 1)


def prepare_distances(row):
    key = "/".join(row[name] for name in ("signal", "execution", "security_id"))
    status, cohort = row["status"], row["cohort"]
    if cohort not in COHORTS[1:] or status not in {"OK", "UNKNOWN"}:
        raise ValueError(f"{key}: несогласованный статус или состав выпуска")
    mark, close, price = (
        optional_integer(row, field, key)
        for field in ("mark_cents", "close_cents", "execution_cents")
    )
    if any(value is not None and value <= 0 for value in (mark, close, price)):
        raise ValueError(f"{key}: неположительная цена или отметка")
    if close is not None and price is not None and close != price:
        raise ValueError(f"{key}: цены исполнения и закрытия расходятся")
    if status == "OK" and None in (mark, close, price):
        raise ValueError(f"{key}: исходные цены неполны при статусе OK")

    distances = {}
    for side, sign, round_limit in (("buy", 1, floor), ("sell", -1, ceil)):
        unrounded = Fraction(mark * (20 + sign), 20) if mark is not None else None
        limit = round_limit(unrounded) if unrounded is not None else None
        recorded = optional_integer(row, f"{side}_limit_cents", key)
        if limit != recorded:
            raise ValueError(f"{key}/{side}: лимит расходится с округленной формулой")
        distance = Distance(price if status == "OK" else None, limit, unrounded, sign)
        if distance.cents != optional_integer(row, f"{side}_margin_cents", key):
            raise ValueError(f"{key}/{side}: исходная дистанция расходится с расчетом")
        if distance.outcome() != row[f"{side}_status"]:
            raise ValueError(f"{key}/{side}: исходное условие не сходится по цене и лимиту")
        distances[side] = distance

    subject = {name: row[name] for name in ("signal", "execution", "security_id", "symbol", "cohort", "status")}
    subject.update({
        "mark_cents": mark, "close_cents": close, "execution_cents": price,
        "mark_issue": row.get("mark_issue", ""), "close_issue": row.get("close_issue", ""),
        "execution_issue": row.get("execution_issue", ""),
    })
    return subject, distances


def distance_fields(side, distance):
    fields = {
        f"{side}_limit_cents": distance.limit,
        f"{side}_unrounded_limit_cents": distance.unrounded_limit,
        f"{side}_rounding_penalty_cents": distance.rounding_penalty,
        f"{side}_distance_cents": distance.cents,
        f"{side}_distance_bp": distance.bp,
        f"{side}_distance_to_unrounded_bp": distance.unrounded_bp,
        f"{side}_first_failing_whole_cents": first_failing_whole(distance.cents),
        f"{side}_first_failing_whole_bp": first_failing_whole(distance.bp),
    }
    for bp in STRESS_BP:
        actual = distance.outcome(bp)
        unrounded = distance.outcome(bp, unrounded=True)
        fields[f"{side}_status_{bp}_bp"] = actual
        fields[f"{side}_rounding_only_refusal_{bp}_bp"] = (
            None if actual == "UNKNOWN" else int(actual == "LIMIT_FAIL" and unrounded == "PASS")
        )
    return fields


def sensitivity_row(qualifiers, distances, stress_bp):
    rounded = Counter(check.outcome(stress_bp) for check in distances)
    unrounded = Counter(check.outcome(stress_bp, unrounded=True) for check in distances)
    known = rounded["PASS"] + rounded["LIMIT_FAIL"]
    penalties = [check.rounding_penalty for check in distances if check.rounding_penalty is not None]
    return {
        **qualifiers, "adverse_bp": stress_bp, "keys": len(distances),
        "known": known, "unknown": rounded["UNKNOWN"],
        "pass": rounded["PASS"], "limit_fail": rounded["LIMIT_FAIL"],
        "refusal_share_among_known": Fraction(rounded["LIMIT_FAIL"], known) if known else None,
        "unrounded_pass": unrounded["PASS"], "unrounded_limit_fail": unrounded["LIMIT_FAIL"],
        "rounding_only_refusals": unrounded["PASS"] - rounded["PASS"],
        "known_rounding_penalties": len(penalties),
        "nonzero_rounding_penalties": sum(penalty > 0 for penalty in penalties),
        "max_rounding_penalty_cents": max(penalties, default=None),
    }


def first_boundary(rows, side, field, unit):
    measures = []
    for subject, distances in rows:
        check = distances[side]
        margin = getattr(check, field)
        if margin is not None and margin >= 0:
            measures.append((margin, subject, check))
    threshold = min((margin for margin, _, _ in measures), default=None)
    winners = [(subject, check) for margin, subject, check in measures if margin == threshold]
    return {
        f"threshold_inclusive_{unit}": threshold,
        f"first_failing_whole_{unit}": first_failing_whole(threshold),
        f"witness_count_{unit}": len(winners),
        f"witness_keys_{unit}": "|".join(
            "/".join(subject[name] for name in ("signal", "execution", "security_id"))
            for subject, _ in winners
        ),
        f"witness_symbols_{unit}": "|".join(subject["symbol"] for subject, _ in winners),
        f"witness_prices_cents_{unit}": "|".join(str(check.price) for _, check in winners),
        f"witness_rounded_limits_cents_{unit}": "|".join(str(check.limit) for _, check in winners),
        f"witness_unrounded_limits_cents_{unit}": "|".join(str(check.unrounded_limit) for _, check in winners),
    }


def limit_tables(limits):
    """Фиксированные лимиты, пересечения и накопленные счетчики по сетке"""
    by_signal = {}
    groups = defaultdict(list)
    observations = []
    detail = []

    for row in sorted(limits, key=lambda value: (value["signal"], value["execution"], value["security_id"])):
        subject, distances = prepare_distances(row)
        signal, execution, issue = (subject[name] for name in ("signal", "execution", "security_id"))
        existing = by_signal.setdefault(signal, execution)
        if existing != execution:
            raise ValueError(f"{signal}/{execution}/{issue}: разные даты исполнения на сигнале")
        bucket = groups[signal]
        if bucket and bucket[-1][0]["security_id"] == issue:
            raise ValueError(f"{signal}/{execution}/{issue}: повтор ключа")
        bucket.append((subject, distances))
        observations.append((subject, distances))
        detail.append({
            **subject,
            **distance_fields("buy", distances["buy"]),
            **distance_fields("sell", distances["sell"]),
        })

    sensitivity, changes = [], []
    periods = [("WINDOW", signal, by_signal[signal], groups[signal]) for signal in groups]
    periods.append(("ANNUAL", "", "", observations))
    for scope, signal, execution, rows in periods:
        for cohort in COHORTS:
            chosen = [entry for entry in rows if cohort == "ALL" or entry[0]["cohort"] == cohort]
            for side in SIDES:
                qualifiers = {
                    "scope": scope, "signal": signal, "execution": execution, "cohort": cohort, "side": side,
                }
                distances = [entry[1][side] for entry in chosen]
                sensitivity.extend(sensitivity_row(qualifiers, distances, bp) for bp in STRESS_BP)
                base = Counter(check.outcome() for check in distances)
                changes.append({
                    **qualifiers, "keys": len(chosen), "baseline_pass": base["PASS"],
                    "baseline_limit_fail": base["LIMIT_FAIL"], "baseline_unknown": base["UNKNOWN"],
                    "boundary_status": "OK" if base["PASS"] else "NO_BASELINE_PASS",
                    **first_boundary(chosen, side, "cents", "cents"),
                    **first_boundary(chosen, side, "bp", "bp"),
                    **first_boundary(chosen, side, "unrounded_bp", "unrounded_bp"),
                })
    return {
        "limit_distances.csv": detail,
        "limit_sensitivity.csv": sensitivity,
        "first_limit_changes.csv": changes,
    }
