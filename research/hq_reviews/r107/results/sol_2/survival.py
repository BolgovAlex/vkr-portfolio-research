"""Ретроспективный отбор по концу окна и его границы по численностям."""

from fractions import Fraction
import re
from typing import NoReturn


DEPTHS = (1, 12, 61, 62)
WINDOWS = (25, 35, 40, 50)
SIZES = (8, 16)
FIRST_RETURN = 1972
LAST_RETURN = 2021


def _reject(location, status="STOP") -> NoReturn:
    raise ValueError(f"{status} {location}")


def _count(value, location) -> int:
    if value is None:
        _reject(location, "UNKNOWN")
    if type(value) is not int or value < 0:
        _reject(location)
    return value


def _ordinal(value, label) -> int:
    if value is None:
        _reject(label, "UNKNOWN")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", value) or value.startswith("0000"):
        _reject(label)
    return int(value[:4]) * 12 + int(value[4:]) - 1


def _index(rows, label):
    if rows is None:
        _reject(f"{label}/calendar", "UNKNOWN")
    if not isinstance(rows, (list, tuple)):
        _reject(f"{label}/calendar")
    result = {}
    previous = None
    for row in rows:
        if row is None:
            _reject(f"{label}/row", "UNKNOWN")
        if not isinstance(row, dict):
            _reject(f"{label}/row")
        ym = row.get("ym")
        month = _ordinal(ym, f"{label}/ym")
        if previous is not None:
            if month <= previous:
                _reject(f"{label}/{ym}/order")
            if month != previous + 1:
                _reject(f"{label}/{ym}/gap", "UNKNOWN")
        result[ym] = row
        previous = month
    if not result:
        _reject(f"{label}/calendar", "UNKNOWN")
    return result


def compare_months(breadth, terminal):
    """Соединить два полных календаря по ym для закрытого ретроспективного окна."""
    observed = _index(breadth, "breadth")
    matched = _index(terminal, "terminal")
    if observed.keys() - matched.keys():
        _reject(f"terminal/{min(observed.keys() - matched.keys())}", "UNKNOWN")
    if matched.keys() - observed.keys():
        _reject(f"terminal/{min(matched.keys() - observed.keys())}")
    endpoint = next(reversed(observed))
    end_count = _count(observed[endpoint].get("n1"), f"breadth/{endpoint}/n1")
    rows = []
    for ym, source in observed.items():
        return_month = source.get("return_month")
        signal_ordinal = _ordinal(ym, f"breadth/{ym}/ym")
        year, month = divmod(signal_ordinal + 1, 12)
        expected = f"{year:04d}-{month + 1:02d}"
        if return_month is None:
            _reject(f"breadth/{ym}/return_month", "UNKNOWN")
        if return_month != expected:
            _reject(f"breadth/{ym}/return_month")
        previous = None
        for depth in DEPTHS:
            pairs = _count(source.get(f"n{depth}"), f"breadth/{ym}/n{depth}")
            kept = _count(matched[ym].get(f"last{depth}"), f"terminal/{ym}/last{depth}")
            if kept > min(pairs, end_count) or (ym == endpoint and kept != pairs):
                _reject(f"terminal/{ym}/last{depth}")
            lost = pairs - kept
            values = (pairs, kept, lost)
            if previous is not None and any(current > former for current, former in zip(values, previous)):
                _reject(f"nesting/{ym}/{depth}")
            rows.append(dict(ym=ym, return_month=return_month, depth=depth, pairs=pairs, kept=kept, lost=lost))
            previous = values
    return rows


def loss_rates(rows):
    """Вернуть точные доли с числом месяцев, для которых отношение определено."""
    pairs = sum(row["pairs"] for row in rows)
    kept = sum(row["kept"] for row in rows)
    lost = pairs - kept
    ratios = [Fraction(row["lost"], row["pairs"]) for row in rows if row["pairs"]]
    pooled = Fraction(lost, pairs) if pairs else None
    mean = sum(ratios) / len(ratios) if ratios else None
    return dict(months=len(rows), rate_months=len(ratios), pairs=pairs, kept=kept, lost=lost, loss_pair=pooled,
                loss_month_mean=mean, difference=pooled - mean if pooled is not None and mean is not None else None)


def key_partition(window, monthly):
    """Разложить разные ключи n1 по краям окна и присутствию на всех датах."""
    keys = ("years", "unique_ids", "always", "first", "last", "both_ends")
    years, unique, always, first, last, both = (_count(window.get(key), f"window/{key}") for key in keys)
    if not years:
        _reject("window/years")
    if len(monthly) < years * 12:
        _reject(f"window/{years}/months", "UNKNOWN")
    if len(monthly) != years * 12 or any(row["depth"] != 1 for row in monthly):
        _reject(f"window/{years}/months")
    if (first, last, both) != (monthly[0]["pairs"], monthly[-1]["pairs"], monthly[0]["kept"]):
        _reject(f"window/{years}/ends")
    if not 0 <= always <= both <= min(first, last) or unique < first + last - both:
        _reject(f"window/{years}/counts")
    if unique < max(row["pairs"] for row in monthly) or unique - last > sum(row["lost"] for row in monthly):
        _reject(f"window/{years}/unique_ids")
    minimum_always = max(0, last - sum(last - row["kept"] for row in monthly))
    if not minimum_always <= always <= min(row["kept"] for row in monthly):
        _reject(f"window/{years}/always")
    return dict(
        years=years, unique_ids=unique, first=first, last=last, both_ends=both,
        first_only=first - both, last_only=last - both, neither_end=unique - first - last + both,
        both_always=always, both_with_gaps=both - always, unique_absent_last=unique - last,
    )


def account_bounds(pairs, kept, size):
    """Границы числа исчезающих ключей среди size разных ключей текущего среза."""
    pairs = _count(pairs, "account/pairs")
    kept = _count(kept, "account/kept")
    size = _count(size, "account/size")
    if kept > pairs:
        _reject("account/kept")
    if size > pairs:
        _reject("account/size")
    return dict(min_lost=max(0, size - kept), max_lost=min(size, pairs - kept))
