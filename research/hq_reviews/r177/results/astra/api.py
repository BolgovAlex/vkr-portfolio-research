"""Выбор целых сумм J+K и L+M по двум законам роста R177"""

from fractions import Fraction
from math import prod

from r160.results.astra.api import _Point, _select
from r177 import feed


def _check(ctx, benchmark):
    feed.require(isinstance(ctx, feed.Context), "Контекст")
    feed.require(
        all(type(v) is int for v in (ctx.nav, ctx.stock, ctx.cash, ctx.debit, ctx.max_count))
        and ctx.nav > 0 and min(ctx.stock, ctx.cash) >= 0 and ctx.debit >= feed.MARK
        and ctx.max_count <= sum(feed.MAX_Q),
        "Условия счета",
    )
    for law in (ctx.H, ctx.B):
        feed.require(
            type(law) is tuple and len(law) == 12 and all(
                type(row) is tuple and len(row) == 3 and all(type(x) is int for x in row)
                for row in law
            ),
            "Сценарии роста",
        )
    feed.require(
        benchmark is None or (
            type(benchmark) is tuple and len(benchmark) == 2
            and all(type(x) is int and x > 0 for x in benchmark)
        ),
        "Внешние максимумы",
    )


def _ratio(point, tops):
    h, b = tops
    if h * point.b >= b * point.h:
        return Fraction(h, point.h)
    return Fraction(b, point.b)


def choose(ctx, benchmark=None):
    """Один набор произведений на область, включая контроль и внешний эталон"""
    _check(ctx, benchmark)
    points = {
        pair: _Point(pair, sum(pair), prod(feed.wealth(ctx, pair, "H")),
                     prod(feed.wealth(ctx, pair, "B")))
        for pair in feed.pairs(ctx)
    }
    # Цена покупки одинакова, порядок по обороту совпадает с порядком по количеству
    choice = _select(points.values())
    result = {k: choice[k] for k in (
        "status", "feasible", "within", "h", "b", "q", "minimax", "ratio"
    )}
    result.update(fixed=None, fixed_ratio=None, control_ratio=None, tops=None,
                  benchmark_ratio=None)
    if not points:
        return result

    tops = (points[result["h"]].h, points[result["b"]].b)
    control = points[feed.grouped(feed.control(ctx))]
    # При фиксированном обороте сравниваем с максимумами всей области
    value, pair = min(
        (_ratio(p, tops), p.q) for p in points.values() if p.turn == control.turn
    )
    result.update(tops=tops, fixed=pair, fixed_ratio=value.as_integer_ratio(),
                  control_ratio=_ratio(control, tops).as_integer_ratio())
    if benchmark is not None:
        best = min(_ratio(p, benchmark) for p in points.values())
        result["benchmark_ratio"] = best.as_integer_ratio()
    return result


def _comparisons():
    for k, early, bp, profile in feed.cases():
        if not early:
            continue
        key = (k, True, bp, profile)
        wide = feed.example(*key)
        narrow = feed.example(k, False, bp, profile)
        feed.require(
            (wide.nav, wide.stock, wide.debit, wide.H, wide.B)
            == (narrow.nav, narrow.stock, narrow.debit, narrow.H, narrow.B)
            and wide.max_count >= narrow.max_count,
            "Вложенность",
        )
        first = choose(wide)
        second = choose(narrow, benchmark=first["tops"])
        feed.require(
            first["feasible"] >= second["feasible"] > 0
            and all(x >= y for x, y in zip(first["tops"], second["tops"], strict=True)),
            "Максимумы областей",
        )
        yield key, first, second


def study():
    primary = None
    conflicts = no_trade = over = relative = common = 0
    for key, early, late in _comparisons():
        if key == feed.PRIMARY:
            primary = early
        for result in (early, late):
            conflicts += result["status"] == "CONFLICT"
            no_trade += result["status"] == "PLAN" and result["q"] == (0, 0)
            num, den = result["control_ratio"]
            over += 200 * num > 201 * den
        wider = Fraction(*early["ratio"])
        relative += wider > Fraction(*late["ratio"])
        common += wider > Fraction(*late["benchmark_ratio"])
    feed.require(primary is not None and common == 0, "Сравнение с единым эталоном")
    return dict(primary=primary, conflicts=conflicts, no_trade_plans=no_trade,
                control_over_budget=over, worse_relative=relative, worse_common=common)
