"""Разность двух соседних месячных срезов состава"""

from datetime import date
from math import isfinite

FIELDS = (
    "momentum_21",
    "momentum_63",
    "momentum_126",
    "momentum_252",
    "volatility_21_annualized",
    "volatility_63_annualized",
    "drawdown_252",
    "rsi_14",
    "relative_volume_20",
    "parkinson_21_annualized",
    "atr_14_pct",
)
FIELD_SET = frozenset(FIELDS)


def _index_slice(rows, label):
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{label}: нужен непустой список строк с датой")
    day = None
    indexed = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{label}: строка должна быть словарем")
        row_day = row.get("day")
        if not isinstance(row_day, str):
            raise ValueError(f"{label}: отсутствует дата ISO")
        if day is None:
            day = row_day
        elif row_day != day:
            raise ValueError(f"{label}: разные даты внутри среза")
        ticker = row.get("ticker")
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError(f"{label}: нужен непустой ticker")
        if ticker in indexed:
            raise ValueError(f"{label}: повтор {day}, {ticker}")
        if type(row.get("observed")) is not bool:
            raise ValueError(f"{label}: требуется логическое observed для {ticker}")
        values = row.get("values")
        if not isinstance(values, dict) or values.keys() != FIELD_SET:
            raise ValueError(f"{label}: нужны 11 ключей values для {ticker}")
        for field, value in values.items():
            if value is None:
                continue
            if type(value) not in (int, float) or (type(value) is float and not isfinite(value)):
                raise ValueError(f"{label}: {ticker}, {field} требует конечного числа или None")
        indexed[ticker] = row
    try:
        parsed = date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError(f"{label}: неверная дата ISO {day}") from exc
    if parsed.isoformat() != day:
        raise ValueError(f"{label}: требуется дата YYYY-MM-DD")
    return parsed, indexed


def roster(previous, current) -> dict:
    """Вернуть точные архивные метки, признаки полноты и разность составов"""
    prior_day, prior = _index_slice(previous, "previous")
    day, latest = _index_slice(current, "current")
    month_difference = 12 * (day.year - prior_day.year) + day.month - prior_day.month
    if month_difference != 1:
        raise ValueError("previous и current должны быть соседними месяцами по возрастанию")

    members = sorted(latest)
    return {
        "day": day.isoformat(),
        "members": members,
        "entered": sorted(latest.keys() - prior.keys()),
        "exited": sorted(prior.keys() - latest.keys()),
        "retained": sorted(prior.keys() & latest.keys()),
        "no_close": [ticker for ticker in members if not latest[ticker]["observed"]],
        "incomplete": [ticker for ticker in members if None in latest[ticker]["values"].values()],
    }
