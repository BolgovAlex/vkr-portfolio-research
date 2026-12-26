"""Точные границы вкладов второго пакета при заданных уступках"""

import json
from collections.abc import Mapping
from typing import TypedDict

from .inputs import MODELS, PAIRS, SCOPE


TARGET_ORDER = MODELS + tuple(f"{left}-{right}" for left, right in PAIRS)
IDENTITY_FIELDS = ("variant", "kind", "target", "model", "pair")
BOUND_FIELDS = (
    *IDENTITY_FIELDS,
    "base_micro",
    "common_min_micro",
    "common_max_micro",
    "separate_min_micro",
    "separate_max_micro",
    "common_cancellation_micro",
    "scope",
)
WITNESS_FIELDS = (
    *IDENTITY_FIELDS,
    "extremum",
    "effect_micro",
    "default_concession_cents",
    "changed_prices_json",
    "scope",
)

Key = tuple[str, str]
PriceMap = Mapping[Key, int]
Extremum = tuple[int, dict[Key, int]]


class Profile(TypedDict):
    kind: str
    left: str
    right: str | None
    base_micro: int
    weights: Mapping[Key, int]


def _validate_profile(target: str, profile: Profile, caps: PriceMap):
    if type(profile["base_micro"]) is not int:
        raise ValueError(f"Денежный эффект должен быть целым micro для {target}")
    for key, weight in profile["weights"].items():
        if key not in caps or type(weight) is not int or (profile["kind"] == "BOOK" and weight < 0):
            raise ValueError(f"Некорректный коэффициент {target} по ключу {key}")


def _common_extrema(profile: Profile, caps: PriceMap) -> tuple[Extremum, Extremum]:
    """Минимум использует предел при положительном весе, максимум при отрицательном"""
    weights = profile["weights"]
    minimum_concessions = {key: caps[key] for key, weight in weights.items() if weight > 0 and caps[key] > 0}
    maximum_concessions = {key: caps[key] for key, weight in weights.items() if weight < 0 and caps[key] > 0}
    base = profile["base_micro"]
    return (
        (base - sum(weights[key] * cents for key, cents in minimum_concessions.items()), minimum_concessions),
        (base - sum(weights[key] * cents for key, cents in maximum_concessions.items()), maximum_concessions),
    )


def _separate_bounds(
    pair: Profile,
    caps: PriceMap,
    profiles: Mapping[str, Profile],
    common: Mapping[str, tuple[Extremum, Extremum]],
) -> tuple[int, int, int]:
    left, right = pair["left"], pair["right"]
    if right is None or any(model not in common or profiles[model]["kind"] != "BOOK" for model in (left, right)):
        raise ValueError(f"Отсутствует книга для пары {left}-{right}")

    left_profile = profiles[left]
    right_profile = profiles[right]
    left_weights = left_profile["weights"]
    right_weights = right_profile["weights"]
    if pair["base_micro"] != left_profile["base_micro"] - right_profile["base_micro"] or any(
        pair["weights"].get(key, 0) != left_weights.get(key, 0) - right_weights.get(key, 0) for key in caps
    ):
        raise ValueError(f"Профиль пары расходится с профилями книг {left}-{right}")

    left_extrema = common[left]
    right_extrema = common[right]
    lower = left_extrema[0][0] - right_extrema[1][0]
    upper = left_extrema[1][0] - right_extrema[0][0]
    cancellation = sum(caps[key] * min(left_weights.get(key, 0), right_weights.get(key, 0)) for key in caps)
    return lower, upper, cancellation


def _witness_json(concessions: PriceMap, prices: PriceMap) -> str:
    changed_prices = []
    for (security_id, side), cents in sorted(concessions.items()):
        shift = cents if side == "BUY" else -cents
        changed_prices.append(
            {
                "security_id": security_id,
                "side": side,
                "concession_cents": cents,
                "price_cents": prices[(security_id, side)] + shift,
            }
        )
    return json.dumps(changed_prices, separators=(",", ":"), sort_keys=True)


def analyze_bounds(
    caps: PriceMap, prices: PriceMap, profiles: Mapping[str, Mapping[str, Profile]]
) -> dict[str, tuple[tuple[str, ...], list[dict[str, int | str]]]]:
    """Вернуть точные границы и цены, реализующие общий экстремум"""
    if set(caps) != set(prices):
        raise ValueError("Ключи общего предела расходятся с ключами исходных цен")
    for key, cap in caps.items():
        price = prices[key]
        if key[1] not in ("BUY", "SELL") or type(cap) is not int or type(price) is not int or cap < 0 or price <= 0:
            raise ValueError(f"Некорректный предел уступки или цена по ключу {key}")
        if key[1] == "SELL" and price - cap <= 0:
            raise ValueError(f"Уступка выводит цену продажи из положительной области по ключу {key}")

    rows = []
    witnesses = []
    for variant, group in profiles.items():
        common = {}
        for target, profile in group.items():
            if target not in TARGET_ORDER or profile["kind"] not in ("BOOK", "PAIR"):
                raise ValueError(f"Некорректная цель сравнения {variant}/{target}")
            _validate_profile(target, profile, caps)
            common[target] = _common_extrema(profile, caps)
        for target in TARGET_ORDER:
            if target not in group:
                continue
            profile = group[target]
            lower, upper = common[target]
            if profile["kind"] == "PAIR":
                separate_min, separate_max, cancellation = _separate_bounds(profile, caps, group, common)
            else:
                separate_min, separate_max, cancellation = lower[0], upper[0], 0
            identity = {
                "variant": variant,
                "kind": profile["kind"],
                "target": target,
                "model": target if profile["kind"] == "BOOK" else "",
                "pair": target if profile["kind"] == "PAIR" else "",
                "scope": SCOPE,
            }
            rows.append(
                {
                    **identity,
                    "base_micro": profile["base_micro"],
                    "common_min_micro": lower[0],
                    "common_max_micro": upper[0],
                    "separate_min_micro": separate_min,
                    "separate_max_micro": separate_max,
                    "common_cancellation_micro": cancellation,
                }
            )
            for name, (value, concessions) in zip(("MIN", "MAX"), (lower, upper), strict=True):
                witnesses.append(
                    {
                        **identity,
                        "extremum": name,
                        "effect_micro": value,
                        "default_concession_cents": 0,
                        "changed_prices_json": _witness_json(concessions, prices),
                    }
                )
    return {"bounds.csv": (BOUND_FIELDS, rows), "bound_witnesses.csv": (WITNESS_FIELDS, witnesses)}
