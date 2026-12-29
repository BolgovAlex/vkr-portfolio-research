"""Свод оборота, проверки допуска и достигающие границы назначения баз"""

from dataclasses import dataclass
from fractions import Fraction

from archive import BP_SCALE, DISCOUNTS, START_MICRO, YEARS, require
from turnover_math import (
    ERROR, LIMIT, Bounds, add, combine, crossing, full_sum, monthly_bases, monthly_bounds, ratio, subtract,
)


PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))


@dataclass(frozen=True, slots=True)
class BookTurnover:
    base: Bounds
    fixed: Fraction | None
    recorded: int
    missing: int


def monthly_row(batch):
    proxy, gross = batch.proxy, batch.gross
    bound = monthly_bounds(gross, proxy, batch.strict_status)
    lower_base, upper_base = monthly_bases(proxy, batch.strict_status)
    fixed = ratio(gross, START_MICRO)
    return dict(
        year=batch.year, model=batch.model, month=batch.month, execution=batch.execution,
        gross_micro=gross, recorded=batch.recorded, missing=batch.missing,
        strict_status=batch.strict_status, proxy_micro=proxy,
        base_for_min_micro=upper_base, base_for_max_micro=lower_base,
        base=bound.proxy, low=bound.low, high=bound.high,
        fixed_start_base=fixed, denominator_effect=subtract(bound.proxy, fixed),
        coverage="OK" if bound.proxy is not None else "UNKNOWN",
    )


def book_total(rows):
    return BookTurnover(
        combine([Bounds(row["base"], row["low"], row["high"]) for row in rows]),
        full_sum(row["fixed_start_base"] for row in rows),
        sum(row["recorded"] for row in rows),
        sum(row["missing"] for row in rows),
    )


def turnover_row(end, book):
    addition = ratio(end.gross, end.nav)
    addition_mark = ratio(end.stocks, end.nav)
    addition_fixed = ratio(end.gross, START_MICRO)
    base_effect = subtract(book.base.proxy, book.fixed)
    exit_effect = subtract(addition, addition_fixed)
    total = book.base.shifted(addition)
    return dict(
        year=end.year, model=end.model, b=end.b, base=book.base.proxy, addition=addition, total=total.proxy,
        base_low=book.base.low, base_high=book.base.high,
        total_low=total.low, total_high=total.high,
        addition_at_mark=addition_mark, discount_effect_on_addition=subtract(addition, addition_mark),
        denominator_exit_nav_micro=end.nav, exit_stocks_micro=end.stocks, exit_gross_micro=end.gross,
        exit_rights_in_nav_micro=end.rights,
        base_fixed_start=book.fixed, base_denominator_effect=base_effect,
        exit_addition_fixed_start=addition_fixed, exit_denominator_effect=exit_effect,
        total_fixed_start=add(book.fixed, addition_fixed), total_denominator_effect=add(base_effect, exit_effect),
        recorded=book.recorded, missing=book.missing, status="OK" if total.proxy is not None else "UNKNOWN",
        strict_status="UNKNOWN", coverage="RECORDED_ONLY",
    )


def pair_row(year, pair, bounds):
    return dict(
        year=year, pair=pair, gap=bounds.proxy, low=bounds.low, high=bounds.high,
        proxy_test=bounds.proxy_test, strict_status="UNKNOWN",
        range_test=bounds.range_test, threshold=LIMIT,
    )


def curve_rows(year, pair, base, exit_gap):
    rows = []
    for field in ("proxy", "low", "high"):
        without_sale = getattr(base, field)
        curve = crossing(without_sale, exit_gap)
        rows.append(dict(
            year=year, pair=pair, bound=field.upper(), status=curve.status, b=curve.b,
            affine_root_bp=curve.affine_root, gap_at_b0=curve.gap_at_zero, gap_at_b500=curve.gap_at_500,
            base_gap=without_sale, mark_exit_gap=exit_gap, slope_per_bp=curve.slope,
            passing_from_bp=curve.pass_from, passing_through_bp=curve.pass_through,
            threshold=LIMIT, equality_passes=True,
        ))
    return rows


def witness_rows(year, pair, left, right, add_left, add_right):
    out = []
    for edge, a, b, scale_l, scale_r in (
        ("LOW", left.low, right.high, 1 + ERROR, 1 - ERROR),
        ("HIGH", left.high, right.low, 1 - ERROR, 1 + ERROR),
    ):
        base = subtract(a, b)
        addition = subtract(add_left, add_right)
        curve = crossing(base, addition)
        out.append(dict(
            year=year, pair=pair, bound=edge,
            left_scale_on_unknown=scale_l, right_scale_on_unknown=scale_r, scale_on_known=1,
            left_base_turnover=a, right_base_turnover=b, gap_without_exit=base,
            left_exit_at_mark=add_left, right_exit_at_mark=add_right,
            exit_gap_at_mark=addition, gap_at_b0=curve.gap_at_zero, gap_at_b500=curve.gap_at_500,
            gap_at_b10=add(base, addition * ratio(BP_SCALE-10, BP_SCALE)) if addition is not None else None,
            status="OK" if base is not None and addition is not None else "UNKNOWN",
        ))
    return out


def analyze(books, terminal):
    result = {name: [] for name in ("monthly", "turnover", "no_exit", "limits", "roots", "witnesses")}
    totals, at_discount = {}, {}
    for key, series in books.items():
        rows = [monthly_row(batch) for batch in series]
        result["monthly"].extend(rows)
        totals[key] = book_total(rows)
        for discount in DISCOUNTS:
            row = turnover_row(terminal[(*key, discount, 0)], totals[key])
            result["turnover"].append(row)
            at_discount[(*key, discount)] = row

    for year in YEARS:
        for left, right in PAIRS:
            pair = f"{left}-{right}"
            book_left, book_right = totals[year, left], totals[year, right]
            base = book_left.base.difference(book_right.base)
            pre = pair_row(year, pair, base)
            result["no_exit"].append(pre)
            reference_l = at_discount[year, left, 0]
            reference_r = at_discount[year, right, 0]
            add_left, add_right = reference_l["addition_at_mark"], reference_r["addition_at_mark"]
            mark_gap = subtract(add_left, add_right)
            result["roots"].extend(curve_rows(year, pair, base, mark_gap))
            result["witnesses"].extend(witness_rows(year, pair, book_left.base, book_right.base, add_left, add_right))

            for discount in DISCOUNTS:
                a = at_discount[year, left, discount]["addition"]
                b = at_discount[year, right, discount]["addition"]
                shift = subtract(a, b)
                if shift is not None and mark_gap is not None:
                    require(shift == mark_gap * ratio(BP_SCALE-discount, BP_SCALE),
                            f"Нелинейный сдвиг оборота {year}/{pair}/{discount}")
                bounds = base.shifted(shift)
                point = pair_row(year, pair, bounds)
                point.update(
                    b=discount, gap_without_exit=base.proxy, gap_change=shift,
                    left_addition=a, right_addition=b,
                    proxy_test_without_exit=pre["proxy_test"], range_test_without_exit=pre["range_test"],
                )
                result["limits"].append(point)
    return result
