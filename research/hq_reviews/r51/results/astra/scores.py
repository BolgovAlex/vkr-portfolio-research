"""Средние логарифмы и сдвиги на общих строках двух оценок"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
from math import prod

from source import BOOKS, FORECASTS, METHODS, N, PAIRS, check

TARGETS = BOOKS + PAIRS


def sign(x):
    return (x > 1) - (x < 1)


def magnitude(x):
    return max(x, 1/x)


def log_value(x, n=N, scale=10000):
    check(x > 0, "логарифм")
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 50, ROUND_HALF_EVEN
        return (Decimal(x.numerator)/Decimal(x.denominator)).ln()*scale/n


def bp(x, n=N):
    return format(log_value(x, n), "z.6f")


def detail(x):
    return format(log_value(x), ".6E") if x != 1 else "0"


def quotient(xs, ys):
    return tuple(x/y for x, y in zip(xs, ys, strict=True))


def factors(v, fee, amounts, rows):
    result = []
    for t, row in enumerate(rows):
        value = v-fee + sum(a*r for a, r in zip(amounts, row, strict=True))
        check(value > 0, ("неположительный множитель", t))
        result.append(F(value, v))
    return tuple(result)


def summary(xs, divisor=1):
    signs = [sign(x) for x in xs]
    lo, hi = min(xs), max(xs)
    return dict(positive=signs.count(1), negative=signs.count(-1), equal=signs.count(0),
                worst_index0=xs.index(lo), worst_bp=bp(lo, divisor),
                best_index0=xs.index(hi), best_bp=bp(hi, divisor))


def evaluate(books, matrices):
    scores, pairs, changes, products = [], [], {}, {}
    for method in METHODS:
        for forecast in FORECASTS:
            rows = matrices[method, forecast]
            by_book = {}
            for m in BOOKS:
                book = books[m]
                old = factors(book.value, book.exit_fee, book.exit_amounts, rows)
                new = factors(book.value, book.full_fee, book.full_amounts, rows)
                by_book[m] = quotient(new, old)
                x, y = prod(old), prod(new)
                scores.append(dict(method=method, forecast=forecast, model=m,
                                   exit_mean_log=format(log_value(x, scale=1), ".6f"),
                                   full_mean_log=format(log_value(y, scale=1), ".6f"),
                                   exit_bp=bp(x), full_bp=bp(y), gain_bp=bp(y/x), sign=sign(y/x),
                                   **summary(by_book[m])))
            for pair in PAIRS:
                i, j = pair.split("-")
                xs = quotient(by_book[i], by_book[j])
                by_book[pair] = xs
                r = prod(xs)
                pairs.append(dict(method=method, forecast=forecast, pair=pair,
                                  gap_bp=bp(r), sign=sign(r), **summary(xs)))
            for key, xs in by_book.items():
                changes[method, forecast, key] = xs
                products[method, forecast, key] = prod(xs)
    return scores, pairs, changes, products


def compare(changes, products, intervals):
    contrasts, contributions = [], []
    groups = [("forecast", s, (s, FORECASTS[0]), (s, FORECASTS[1])) for s in METHODS]
    groups += [("interpolation", f, (METHODS[0], f), (METHODS[1], f)) for f in FORECASTS]
    for axis, fixed, left, right in groups:
        rows, shifts = {}, {}
        for key in TARGETS:
            xs = quotient(changes[*right, key], changes[*left, key])
            x, y = products[*left, key], products[*right, key]
            check(prod(xs) == y/x, (axis, fixed, key))
            rows[key], shifts[key] = xs, y/x
        for key in TARGETS:
            xs, r = rows[key], shifts[key]
            group = BOOKS if key in BOOKS else PAIRS
            largest = max(xs, key=magnitude)
            extremes = summary(xs, N)
            contrasts.append(dict(axis=axis, fixed=fixed, target=key,
                                  shift_bp=bp(r), shift_bp_scientific=detail(r), sign=sign(r),
                                  largest_in_group=int(magnitude(r) == max(magnitude(shifts[k]) for k in group)),
                                  largest_abs_index0=xs.index(largest),
                                  largest_signed_bp_scientific=detail(largest),
                                  **extremes))
        if axis == "forecast":
            for t, (signal, start, end) in enumerate(intervals):
                contribution = {key.replace("-", "").lower()+"_bp": bp(rows[key][t]) for key in TARGETS}
                contributions.append(dict(method=fixed, index0=t, signal=signal, start=start,
                                          end=end, **contribution))
    return contrasts, contributions
