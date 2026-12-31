"""Сравнение двух готовых планов на одном сигнале"""

from fractions import Fraction


def compare(row):
    status = row["status"]
    if status == "STOP":
        return dict(status=status, extra=None, left=None, largest_drop=None)
    clip, ray = row["clip"], row["ray"]
    return dict(
        status=status,
        extra=clip["stock"] - ray["stock"],
        left=sum(row["a"], Fraction(0)) - clip["stock"],
        largest_drop=ray["high"] - clip["high"],
    )
