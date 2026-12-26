"""Границы разложения при общем ценовом ориентире на каждом ключе"""

from dataclasses import dataclass, field
from fractions import Fraction


MODELS = ("B", "H", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
FEES = (3, 10)
SCOPE = "PREFIX_R25_R33"
MICRO_PER_CENT = 10_000


class BenchmarkConflict(ValueError):
    """Конфликт не позволяет выбрать общий ценовой ориентир"""


@dataclass
class ReferenceKey:
    execution: str
    security_id: str
    symbol: str
    signal: str
    signal_cents: int
    close_cents: int
    movement: dict[str, int] = field(default_factory=dict)


def reference_keys(trades):
    keys = {}
    for trade in trades:
        key_id = (trade["execution"], trade["security_id"])
        quote = (trade["signal"], trade["mark_cents"], trade["price_cents"])
        key = keys.get(key_id)
        if key is None:
            key = ReferenceKey(*key_id, trade["symbol"], *quote)
            keys[key_id] = key
        elif quote != (key.signal, key.signal_cents, key.close_cents):
            raise BenchmarkConflict(f"Разные ориентиры на ключе {key_id}")

        model = trade["model"]
        if model in key.movement:
            raise BenchmarkConflict(f"Повтор книги {model} на ключе {key_id}")
        key.movement[model] = (
            trade["signed_qty"] * (key.close_cents - key.signal_cents) * MICRO_PER_CENT
        )
    return [keys[key_id] for key_id in sorted(keys)]


def signed_shares(price, movement):
    if price == 0:
        return None, None
    return Fraction(-movement, price), Fraction(price + movement, price)


def bench_status(statuses, models, fee):
    marks = [statuses[model, fee] for model in models]
    if any(mark not in {"FIXED", "PRO_FORMA"} for mark in marks):
        raise BenchmarkConflict(f"Неизвестный статус по {models} при тарифе {fee}")
    return "PRO_FORMA" if "PRO_FORMA" in marks else "FIXED"


def bound_row(subject, models, fee, status, coefficients, price):
    movement_min = sum(min(value, 0) for value in coefficients)
    movement_max = sum(max(value, 0) for value in coefficients)
    timing_at_min, reference_at_min = signed_shares(price, movement_min)
    timing_at_max, reference_at_max = signed_shares(price, movement_max)
    return {
        "scope": SCOPE,
        "fee_bp": fee,
        "mode": "MARK",
        "model": subject if len(models) == 1 else "",
        "pair": subject if len(models) == 2 else "",
        "status": status,
        "price_micro": price,
        "movement_all_signal_micro": sum(coefficients),
        "movement_all_close_micro": 0,
        "movement_min_micro": movement_min,
        "movement_max_micro": movement_max,
        "reference_at_movement_min_micro": price + movement_min,
        "reference_at_movement_max_micro": price + movement_max,
        "timing_share_at_movement_min": timing_at_min,
        "timing_share_at_movement_max": timing_at_max,
        "reference_share_at_movement_min": reference_at_min,
        "reference_share_at_movement_max": reference_at_max,
        "share_status": "DEFINED" if price else "UNDEFINED_ZERO_PRICE",
    }


def benchmark_tables(trades, price_by_model, statuses):
    """Один переключатель на ключе, независимые ключи, точные границы и свидетели"""
    keys = reference_keys(trades)
    models_by_subject: dict[str, tuple[str, ...]] = {model: (model,) for model in MODELS}
    models_by_subject.update({f"{left}-{right}": (left, right) for left, right in PAIRS})
    coefficients = {
        model: [key.movement.get(model, 0) for key in keys] for model in MODELS
    }
    price_effects = dict(price_by_model)
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        coefficients[pair] = [
            a - b for a, b in zip(coefficients[left], coefficients[right], strict=True)
        ]
        price_effects[pair] = price_by_model[left] - price_by_model[right]

    bounds = [
        bound_row(subject, models, fee, bench_status(statuses, models, fee),
                  coefficients[subject], price_effects[subject])
        for fee in FEES
        for subject, models in models_by_subject.items()
    ]

    witness_pairs = []
    witness_choices = []
    bm = coefficients["B-M"]
    bm_status = bench_status(statuses, ("B", "M"), 10)
    for sign, scenario in ((-1, "B_M_MIN_MOVEMENT"), (1, "B_M_MAX_MOVEMENT")):
        selected = [sign * value > 0 for value in bm]
        context = {"scope": SCOPE, "fee_bp": 10, "mode": "MARK", "scenario": scenario}
        for key, contribution, use_signal in zip(keys, bm, selected, strict=True):
            witness_choices.append({
                **context,
                "pair": "B-M",
                "status": bm_status,
                "execution": key.execution,
                "security_id": key.security_id,
                "symbol": key.symbol,
                "signal": key.signal,
                "signal_cents": key.signal_cents,
                "close_cents": key.close_cents,
                "choice": "SIGNAL" if use_signal else "CLOSE",
                "reference_cents": key.signal_cents if use_signal else key.close_cents,
                "bm_movement_if_signal_micro": contribution,
            })
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            movement = sum(
                value for value, use_signal in zip(coefficients[pair], selected, strict=True)
                if use_signal
            )
            price = price_effects[pair]
            timing_share, reference_share = signed_shares(price, movement)
            witness_pairs.append({
                **context,
                "pair": pair,
                "status": bench_status(statuses, (left, right), 10),
                "price_micro": price,
                "movement_micro": movement,
                "reference_micro": price + movement,
                "timing_share": timing_share,
                "reference_share": reference_share,
                "share_status": "DEFINED" if price else "UNDEFINED_ZERO_PRICE",
                "signal_keys": sum(selected),
                "close_keys": len(keys) - sum(selected),
            })

    return {
        "reference_bounds.csv": bounds,
        "reference_choices.csv": witness_choices,
        "reference_pair_witnesses.csv": witness_pairs,
    }
