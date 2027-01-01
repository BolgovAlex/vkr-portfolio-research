"""Достижимые парные разности при трех календарях проскальзывания"""

from math import fsum

from r162 import feed


def _windows(delta, k):
    sums = tuple(fsum(delta[i:i + k]) for i in range(len(delta) - k + 1))
    first = min(range(len(sums)), key=sums.__getitem__)
    last = max(range(len(sums)), key=sums.__getitem__)
    return tuple(range(first, first + k)), tuple(range(last, last + k))


def _scenarios(rows, pair, fee, slip, k=feed.K):
    feed.require(0 < k <= len(rows), "Размер окна")
    low = feed.calendar(rows, pair, fee, slip, k, "low", exact=True)
    high = feed.calendar(rows, pair, fee, slip, k, "high", exact=True)
    block_low, block_high = _windows(feed.effects(rows, pair, fee, slip), k)
    return {
        "exact_low": (slip, low),
        "exact_high": (slip, high),
        "block_low": (slip, block_low),
        "block_high": (slip, block_high),
        "uniform": (slip * k / len(rows), tuple(range(len(rows)))),
    }


def _analysis(rows):
    feed.require(len(rows) == len(feed.DAYS) - 1, "Охват календаря")
    result, schedules = {}, {}
    for fee, slip in feed.GRID:
        key = f"{fee}/{slip}"
        schedules[key] = {
            pair: _scenarios(rows, pair, fee, slip) for pair in feed.PAIRS
        }
        result[key] = {
            pair: {
                name: feed.gap(rows, pair, fee, rate, dates)
                for name, (rate, dates) in options.items()
            }
            for pair, options in schedules[key].items()
        }
    return result, schedules


def concentration(rows):
    """Вернуть все значения D в накопленных натуральных логарифмах"""
    result, _ = _analysis(rows)
    return result
