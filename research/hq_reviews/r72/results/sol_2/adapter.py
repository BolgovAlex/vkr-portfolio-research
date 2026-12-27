"""Точный расчет одной упорядоченной ценовой цепи R72"""

from datetime import date
from fractions import Fraction


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.response = {"status": status, "key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def iso_day(value, key):
    require(isinstance(value, str), key, "Ожидается дата YYYY-MM-DD")
    try:
        result = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Ожидается дата YYYY-MM-DD") from error
    require(result.isoformat() == value, key, "Ожидается дата YYYY-MM-DD")
    return value


def process(request):
    """Вернуть точные рост и максимальную просадку полного окна"""
    try:
        require(isinstance(request, dict) and request.get("op") == "windows", "op", "Ожидается операция windows")
        points = request.get("points")
        require(points is not None, "points", "Ценовая цепь отсутствует", "UNKNOWN")
        require(isinstance(points, list) and len(points) >= 2, "points", "Ожидаются минимум две записи")
        dates, prices = [], []
        first_missing = None
        for i, point in enumerate(points):
            key = f"points/{i}"
            require(isinstance(point, dict), key, "Ожидается запись цены")
            day = iso_day(point.get("date"), f"{key}/date")
            require(not dates or day > dates[-1], f"{key}/date", "Даты повторены или идут вне порядка")
            cents = point.get("cents")
            if cents is None:
                if first_missing is None:
                    first_missing = i
            else:
                require(type(cents) is int and cents > 0, f"{key}/cents", "Ожидаются положительные целые центы")
            dates.append(day)
            prices.append(cents)

        if first_missing is not None:
            return {
                "status": "UNKNOWN", "reason": "Пропущена цена внутри окна",
                "key": f"points/{first_missing}/cents", "first_missing_date": dates[first_missing],
                "last_prefix_date": dates[first_missing - 1] if first_missing else None,
            }

        high = peak = trough = 0
        depth = Fraction(0)
        for i in range(1, len(prices)):
            if prices[i] > prices[high]:
                high = i
            current_depth = Fraction(prices[high] - prices[i], prices[high])
            if current_depth > depth:
                depth, peak, trough = current_depth, high, i
        recovery = next((dates[i] for i in range(trough + 1, len(dates)) if prices[i] >= prices[peak]), None) if depth else None
        return {
            "status": "OK", "gross": str(Fraction(prices[-1], prices[0])), "drawdown": str(depth),
            "peak": dates[peak], "trough": dates[trough], "recovery": recovery,
        }
    except Refusal as error:
        return error.response
