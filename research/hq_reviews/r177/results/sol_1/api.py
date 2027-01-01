"""Точный Марковиц по H на общей области покупок R177"""

from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r177 import feed


def _moments(ctx, pair):
    changes = tuple(wealth - ctx.nav for wealth in feed.wealth(ctx, pair, "H"))
    total = sum(changes)
    dispersion = 12 * sum(change * change for change in changes) - total * total
    score = 24 * ctx.nav * total - 3 * dispersion
    return total, dispersion, score


def _scan(ctx, control=None):
    feed.require(
        isinstance(ctx, feed.Context) and type(ctx.nav) is int and ctx.nav > 0
        and type(ctx.max_count) is int,
        "Контекст Марковица",
    )
    result = dict(pair=None, score=None, total=None, dispersion=None, feasible=0)
    best = None
    fixed = None
    base_score = None
    fixed_count = sum(control) if control is not None else -1
    for pair in feed.pairs(ctx):
        total, dispersion, score = _moments(ctx, pair)
        count = sum(pair)
        rank = (-score, count, pair)
        result["feasible"] += 1
        if best is None or rank < best:
            best = rank
            result.update(pair=pair, score=score, total=total, dispersion=dispersion)
        if count == fixed_count and (fixed is None or rank < fixed):
            fixed = rank
        if pair == control:
            base_score = score

    fixed_pair = None if fixed is None else fixed[2]
    fixed_score = None if fixed is None else -fixed[0]
    return result, fixed_pair, fixed_score, base_score


def markowitz(ctx):
    """Вернуть лучший целый пакет, включая отдельный ответ для пустой области"""
    return _scan(ctx)[0]


def _gain_bp(delta, nav):
    return Fraction(10_000 * delta, 288 * nav * nav)


def study():
    """Отделить изменение состава при прежнем обороте от выбора количества"""
    primary = None
    changed_total = better_fixed = idle = 0
    maximum = max_key = None
    for key in feed.cases():
        ctx = feed.example(*key)
        control = feed.grouped(feed.control(ctx))
        result, _, fixed_score, base_score = _scan(ctx, control)
        feed.require(
            result["pair"] is not None and fixed_score is not None and base_score is not None
            and result["score"] >= fixed_score >= base_score,
            "Общий допустимый контроль",
        )
        if key == feed.PRIMARY:
            primary = result
        count = sum(result["pair"])
        changed_total += count != sum(control)
        idle += count == 0
        better_fixed += fixed_score > base_score
        gain = _gain_bp(fixed_score - base_score, ctx.nav)
        if maximum is None or gain > maximum:
            maximum, max_key = gain, key

    feed.require(primary is not None and maximum is not None, "Основной пример")
    return dict(
        primary=primary, changed_total=changed_total, better_fixed=better_fixed, idle=idle,
        max_fixed_gain_bp=(maximum.numerator, maximum.denominator), max_fixed_key=max_key,
    )
