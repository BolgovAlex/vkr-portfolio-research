"""Прием только закрепленных пар R89 и исходов выпусков R80"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import combinations
from pathlib import Path

from sensitivity import Asset, FEE, Pair, side

BASE_SHA = "ba8a4c46742b74d2368c71a3e1b87d855b869bc3"
BASE = Path("research/hq_reviews")
FORECASTS = BASE / "r89/shared/forecasts.csv"
OUTCOMES = BASE / "r89/shared/outcomes.csv"
ASSETS = BASE / "r80/outcomes.csv"
MANIFEST = BASE / "r89/sol_4.sha256"
KEY = ("year", "signal", "i", "j", "security_i", "security_j")
DENOMINATOR = 120
KNOWN = "CONDITIONAL"
UNKNOWN = "UNKNOWN"
NO_HORIZON = "NO_HORIZON"


def read_csv(root: Path, path: Path) -> list[dict[str, str]]:
    with (root / path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@dataclass(frozen=True, order=True)
class Key:
    year: str
    signal: str
    i: int
    j: int
    security_i: str
    security_j: str

    @classmethod
    def from_row(cls, row: dict[str, str]):
        return cls(row["year"], row["signal"], int(row["i"]), int(row["j"]),
                   row["security_i"], row["security_j"])

    def fields(self) -> dict:
        return dict(zip(KEY, (self.year, self.signal, self.i, self.j, self.security_i, self.security_j), strict=True))

    @property
    def day(self) -> tuple[str, str]:
        return self.year, self.signal


@dataclass(frozen=True)
class SourceAsset:
    key: tuple[str, str, int, str]
    period: tuple[str, str, str]
    status: str
    outcome: Fraction | None
    asset: Asset | None
    problem: str
    missing_interior: str
    bad_events: str


@dataclass(frozen=True)
class Observation:
    key: Key
    left: SourceAsset
    right: SourceAsset
    status: str
    winner: str
    h: Fraction
    b: Fraction
    comparison: Pair | None


def _index(rows, key_fn):
    result = {}
    for row in rows:
        key = key_fn(row)
        if key in result:
            raise ValueError(f"Повтор ключа: {key}")
        result[key] = row
    return result


def _asset_key(row: dict[str, str]) -> tuple[str, str, int, str]:
    return row["year"], row["signal"], int(row["ordinal"]), row["security_id"]


def _period(row: dict[str, str]) -> tuple[str, str, str]:
    return row["entry"], row["exit"], row["sessions"]


def _optional(value: str) -> Fraction | None:
    return Fraction(value) if value else None


def _validate_period(period: tuple[str, str, str], signal: str, status: str):
    entry, exit_, sessions = period
    if status == NO_HORIZON:
        if any(period):
            raise ValueError(f"Непустой срок незавершенного интервала: {signal}")
    elif not date.fromisoformat(signal) < date.fromisoformat(entry) < date.fromisoformat(exit_) or int(sessions) <= 0:
        raise ValueError(f"Непригодный срок: {signal}")


def _source_asset(row: dict[str, str]) -> SourceAsset:
    key, period, status = _asset_key(row), _period(row), row["status"]
    if status not in {KNOWN, UNKNOWN, NO_HORIZON}:
        raise ValueError(f"Неизвестный статус: {key}")
    _validate_period(period, key[1], status)

    observed_return = _optional(row["outcome"])
    if status == KNOWN:
        asset = Asset(Fraction(row["entry_cents"]), Fraction(row["exit_cents"]), Fraction(row["rights_usd"]))
        computed = asset.terms(Fraction(0)).initial - 1
        if computed != observed_return:
            raise ValueError(f"Нулевые издержки не воспроизвели исход R80: {key}")
    else:
        asset = None
        if observed_return is not None:
            raise ValueError(f"Результат при недоступном исходе R80: {key}")
    return SourceAsset(key, period, status, observed_return, asset, row["first_problem"],
                       row["missing_interior"], row["bad_events"])


def _probability(row: dict[str, str], prefix: str) -> Fraction:
    wins, ties, numerator = (int(row[f"{prefix}_{name}"]) for name in ("wins", "ties", "numerator"))
    if wins < 0 or ties < 0 or wins + ties > 60 or 2 * wins + ties != numerator:
        raise ValueError(f"Несогласованный прогноз {prefix}: {Key.from_row(row)}")
    return Fraction(numerator, DENOMINATOR)


def _expected_keys(assets) -> set[Key]:
    by_day = defaultdict(list)
    for year, signal, ordinal, security in assets:
        by_day[year, signal].append((ordinal, security))
    expected = set()
    for (year, signal), items in by_day.items():
        ordered = sorted(items)
        if [ordinal for ordinal, _ in ordered] != list(range(1, 17)) or len({security for _, security in items}) != 16:
            raise ValueError(f"Неоднозначный состав: {year}, {signal}")
        expected.update(Key(year, signal, i, j, left, right) for (i, left), (j, right) in combinations(ordered, 2))
    return expected


def load(root: Path) -> list[Observation]:
    forecast_rows = _index(read_csv(root, FORECASTS), Key.from_row)
    outcome_rows = _index(read_csv(root, OUTCOMES), Key.from_row)
    asset_rows = _index(read_csv(root, ASSETS), _asset_key)
    if forecast_rows.keys() != outcome_rows.keys() or forecast_rows.keys() != _expected_keys(asset_rows):
        raise ValueError("Ключи прогнозов, исходов R89 и состава R80 расходятся")
    assets = {key: _source_asset(row) for key, row in asset_rows.items()}

    result = []
    for key in sorted(forecast_rows):
        out, forecast = outcome_rows[key], forecast_rows[key]
        left = assets[key.year, key.signal, key.i, key.security_i]
        right = assets[key.year, key.signal, key.j, key.security_j]
        if _period(out) != left.period or left.period != right.period:
            raise ValueError(f"Разные сроки пары: {key}")
        if (_optional(out["y_i"]), _optional(out["y_j"])) != (left.outcome, right.outcome):
            raise ValueError(f"Разные исходы R89 и R80: {key}")

        statuses = {left.status, right.status}
        if NO_HORIZON in statuses and statuses != {NO_HORIZON}:
            raise ValueError(f"Несовместимые статусы горизонта: {key}")
        expected_status = NO_HORIZON if statuses == {NO_HORIZON} else UNKNOWN if UNKNOWN in statuses else KNOWN
        if out["status"] != expected_status:
            raise ValueError(f"Разные статусы R89 и R80: {key}")

        comparison, winner = None, ""
        if left.asset is not None and right.asset is not None:
            before = Pair(left.asset.terms(Fraction(0)), right.asset.terms(Fraction(0)))
            winner = side(before.gap_at_zero)
            comparison = Pair(left.asset.terms(FEE), right.asset.terms(FEE))
        if winner != out["winner"]:
            raise ValueError(f"Нулевые издержки не воспроизвели порядок пары: {key}")

        result.append(Observation(key, left, right, expected_status, winner,
                                  _probability(forecast, "h"), _probability(forecast, "b"), comparison))
    return result
