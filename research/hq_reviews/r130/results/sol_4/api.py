"""Месячный контроль по фиксированному календарю источников"""

from r129.results.sol_4.api import evaluate

LAST_SNAPSHOT_END = "2021-10-29"


def series_at(end):
    return "snapshot" if end <= LAST_SNAPSHOT_END else "s02"


def score(signal, w, outcome):
    """Оценка на полных весах, с проверкой дат R129 по календарю закрытий"""
    evaluated = evaluate(signal, w, outcome)
    series = series_at(outcome["day"])
    row = evaluated[series]
    return {
        "series": series,
        "known": row["known_weight"],
        "unknown": row["unknown_weight"],
        "exit_unknown": row["exit_unknown_weight"],
        "exact": row["exact"],
        "flat": row["flat"],
        "exit_loss": row["exit_loss"],
    }
