"""Date standard U.S. equity settlements on a supplied clearing calendar."""

from bisect import bisect_right
from datetime import date


T_PLUS_TWO_START = date(2017, 9, 5)
T_PLUS_ONE_START = date(2024, 5, 28)


def standard_settlement_date(trade_date: date, clearing_days: tuple[date, ...]) -> date:
    """Return the settlement date if the complete clearing-day range covers it."""
    if not clearing_days or any(left >= right for left, right in zip(clearing_days, clearing_days[1:])):
        raise ValueError("Expected a nonempty, strictly increasing clearing calendar")
    if trade_date < date(2000, 1, 1) or trade_date < clearing_days[0]:
        raise ValueError("Trade date is before the supported calendar range")

    lag = 3
    if trade_date >= T_PLUS_ONE_START:
        lag = 1
    elif trade_date >= T_PLUS_TWO_START:
        lag = 2

    index = bisect_right(clearing_days, trade_date) + lag - 1
    if index >= len(clearing_days):
        raise ValueError("Clearing calendar ends before settlement")
    return clearing_days[index]


def main() -> None:
    september_2017 = tuple(date(2017, 9, day) for day in (1, 5, 6, 7, 8))
    may_2024 = tuple(date(2024, 5, day) for day in (24, 28, 29, 30, 31))
    october_2024 = tuple(date(2024, 10, day) for day in (10, 11, 15, 16, 17))
    cases = [
        (date(2017, 9, 1), september_2017, date(2017, 9, 7)),
        (date(2017, 9, 5), september_2017, date(2017, 9, 7)),
        (date(2024, 5, 24), may_2024, date(2024, 5, 29)),
        (date(2024, 5, 28), may_2024, date(2024, 5, 29)),
        (date(2024, 10, 11), october_2024, date(2024, 10, 15)),
        (date(2024, 10, 14), october_2024, date(2024, 10, 15)),
    ]
    for trade_date, calendar, expected in cases:
        actual = standard_settlement_date(trade_date, calendar)
        if actual != expected:
            raise AssertionError(f"{trade_date}: {actual} differs from {expected}")
        print(f"{trade_date} -> {actual}")

    try:
        standard_settlement_date(date(2024, 5, 29), may_2024[:3])
    except ValueError as error:
        if str(error) != "Clearing calendar ends before settlement":
            raise
    else:
        raise AssertionError("An incomplete calendar must fail")
    print("6 settlement cases and 1 incomplete calendar case passed")


if __name__ == '__main__':
    main()
