"""Парная оценка сроков перехода к прежней цели H"""

from math import fsum, isfinite, log
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r159 import feed


CONTROLS = ("fixed", "past")


class UnknownClose(ValueError):
    """Нет наблюдаемого множителя для заданной пробы"""


def _validate_close(rows):
    for row in rows:
        a, b = row["a"], row["b"]
        if a is None or b is None or any(row["net"][key] is None for key in feed.RULES):
            raise UnknownClose("Нет оценки положительной позиции или конца отрезка")
        if not (isfinite(a) and isfinite(b) and a > 0 and b > 0):
            raise ValueError("Множитель закрытия")
        for key in feed.RULES:
            lam = row["lambdas"][key]
            recorded = row["net"][key]
            if not (0 <= lam <= 1 and isfinite(recorded)):
                raise ValueError("Доля или логарифм")
            if abs(recorded - log(a + lam * (b - a))) > feed.EPS:
                raise ValueError("Сверка логарифма с множителем")
        if row["d"] == 0 and (
            a != b or any(row["net"][key] != row["net"]["joint"] for key in CONTROLS)
            or any(row["turn"][key] != row["turn"]["joint"] for key in CONTROLS)
        ):
            raise ValueError("Нулевой отрезок должен иметь общий исход")

    if abs(fsum(row["turn"]["joint"] - row["turn"]["fixed"] for row in rows)) > feed.EPS:
        raise ValueError("Разные суммарные обороты")


def _differences(rows, control):
    return tuple(row["net"]["joint"] - row["net"][control] for row in rows)


def _signs(rows):
    result = {key: dict(better=0, worse=0, equal=0) for key in ("more", "less", "same")}
    for row in rows:
        turnover = row["turn"]["joint"] - row["turn"]["fixed"]
        growth = row["net"]["joint"] - row["net"]["fixed"]
        group = "more" if turnover > feed.EPS else "less" if turnover < -feed.EPS else "same"
        sign = "better" if growth > feed.EPS else "worse" if growth < -feed.EPS else "equal"
        result[group][sign] += 1
    return result


def growth(rows):
    """Fixed заново уравнивает оборот в каждом повторе, past сохраняет пары"""
    _validate_close(rows)
    past = _differences(rows, "past")
    return dict(
        fixed={str(block): feed.resample_fixed(rows, block) for block in feed.BLOCKS},
        past={str(block): feed.interval(past, block) for block in feed.BLOCKS},
        signs=_signs(rows),
    )
