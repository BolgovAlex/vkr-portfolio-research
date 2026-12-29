"""Описание пропусков после независимой фиксации трех групп на каждой дате"""

from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from statistics import mean

from history import FEATURES, LEVELS, shift

PERIODS = ((1997, 2021), (1997, 2000), (2001, 2009), (2010, 2021))
HORIZONS = ("next", "end")
FILTERS = ("basic", "retained", "strict")


def groups(snap, after):
    """Все ключи среза, включая отсутствие признака и известные пустые группы"""
    counts = defaultdict(Counter)
    for series, cells in snap.groups.items():
        check = after[series]
        for feature, level in zip(FEATURES, cells):
            c = counts[feature, level]
            c["size"] += 1
            c["left"] += not check.member_end
            for horizon, present in zip(HORIZONS, (check.close_next, check.close_end)):
                if not present:
                    c["missing_" + horizon] += 1
                    c["left_missing_" + horizon] += not check.member_end
    month = snap.signal[:7]
    for feature in FEATURES:
        for level in LEVELS:
            c = counts[feature, level]
            yield dict(month=month, return_month=shift(month, 1),
                       signal=snap.signal, feature=feature, group=level,
                       size=c["size"], missing_next=c["missing_next"],
                       missing_end=c["missing_end"], left=c["left"],
                       left_missing_next=c["left_missing_next"],
                       left_missing_end=c["left_missing_end"])


def points(value):
    return format(Decimal(value.numerator * 100) / Decimal(value.denominator), ".9f")


def contrasts(low, high, horizon, weighting):
    """На входе две выровненные по месяцам и признаку последовательности групп"""
    if len(low) != len(high) or weighting not in ("monthly", "pooled") or horizon not in HORIZONS + FILTERS:
        raise ValueError("Несогласованные условия сравнения")
    if any((l["month"], l["feature"]) != (h["month"], h["feature"])
           or (l["group"], h["group"]) != ("1", "5") for l, h in zip(low, high)):
        raise ValueError("Несовпадение групп или дат")
    # Только общий носитель, без подстановки нулевой доли при нулевом размере
    pairs = [(l, h) for l, h in zip(low, high) if l["size"] and h["size"]]
    result = dict(weighting=weighting, months=len(pairs),
                  excluded=len(low) - len(pairs), status="OK" if pairs else "UNKNOWN")
    if not pairs:
        return result

    def rate(rows, field):
        if weighting == "pooled":
            return Fraction(sum(r[field] for r in rows), sum(r["size"] for r in rows))
        return mean(Fraction(r[field], r["size"]) for r in rows)

    missing, intersection = "missing_" + horizon, "left_missing_" + horizon
    a, b = zip(*pairs)
    r1, r5 = rate(a, missing), rate(b, missing)
    gap = r5 - r1
    exits = rate(b, intersection) - rate(a, intersection)
    for suffix, rows in (("1", a), ("5", b)):
        result["n" + suffix] = sum(r["size"] for r in rows)
        result["missing" + suffix] = sum(r[missing] for r in rows)
        result["left_missing" + suffix] = sum(r[intersection] for r in rows)
    # Пример бинарной характеристики для проверки границ. Выбытие известно даже без цены
    observed = rate(b, "left") - rate(a, "left") - exits
    result.update(rate1_pct=points(r1), rate5_pct=points(r5), gap_pp=points(gap),
                  left_component_pp=points(exits), retained_component_pp=points(gap - exits),
                  lower_pp=points(-r1), upper_pp=points(r5), width_pp=points(r1 + r5),
                  left_observed_pp=points(observed), left_lower_pp=points(observed - r1),
                  left_upper_pp=points(observed + r5), left_actual_pp=points(observed + exits))
    return result


def compare(rows, features=FEATURES, horizons=HORIZONS):
    by_key = {(r["month"], r["feature"], r["group"]): r for r in rows}
    if len(by_key) != len(rows):
        raise ValueError("Повтор групповой строки")
    for start, finish in PERIODS:
        period = f"{start}-{finish}"
        for feature in features:
            low = [r for r in rows if r["feature"] == feature and r["group"] == "1"
                   and start <= int(r["return_month"][:4]) <= finish]
            high = [by_key[r["month"], feature, "5"] for r in low]
            for horizon in horizons:
                for weighting in ("monthly", "pooled"):
                    yield dict(period=period, feature=feature, horizon=horizon,
                               **contrasts(low, high, horizon, weighting))


def support(rows):
    totals = defaultdict(Counter)
    for row in rows:
        c = totals[row["feature"], row["group"]]
        for field in ("size", "missing_next", "missing_end", "left",
                      "left_missing_next", "left_missing_end"):
            c[field] += row[field]
    for (feature, level), counts in totals.items():
        yield dict(feature=feature, group=level, **counts)


def eligibility(snap, after):
    """На неизменных текущих P раздельно показываем потери из-за проверок двух концов"""
    counts = defaultdict(Counter)
    for k in snap.p:
        check = after[k.series]
        c = counts[snap.groups[k.series][FEATURES.index("mom252")]]
        c["size"] += 1
        c["left"] += not check.member_end
        c["no_adj"] += not check.adj_end
        c["left_no_adj"] += not check.adj_end and not check.member_end
        c["removed_spell"] += check.adj_end and not check.member_end
        c["removed_source"] += check.adj_end and check.member_end and not check.same_source_end
    month = snap.signal[:7]
    for level in LEVELS:
        c = counts[level]
        lost = c["no_adj"] + c["removed_spell"]
        yield dict(month=month, return_month=shift(month, 1), feature="mom252", group=level,
                   size=c["size"], left=c["left"],
                   missing_basic=c["no_adj"], left_missing_basic=c["left_no_adj"],
                   removed_spell=c["removed_spell"], removed_source=c["removed_source"],
                   missing_retained=lost, left_missing_retained=c["left"],
                   missing_strict=lost + c["removed_source"], left_missing_strict=c["left"])
