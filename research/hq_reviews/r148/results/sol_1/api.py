"""Сравнение готового совместного решения с лучшим прежним планом"""


def compare(row, pct):
    if type(pct) is not int or pct not in (0, 50, 100):
        raise ValueError("Доступность выручки")
    plans, full = row["plans"][pct], row["plans"][100]
    if plans is None or full is None:
        return dict(status="STOP", extra=None, missing=None, winner=None)
    winner = plans["winner"]
    stock = plans["best"]["stock"]
    return dict(
        status="OK",
        extra=stock - plans[winner]["stock"],
        missing=full["best"]["stock"] - stock,
        winner=winner,
    )
