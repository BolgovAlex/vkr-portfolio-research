"""Сводки без публикации месячного ряда или характеристик отдельных бумаг"""

from collections.abc import Iterator
from dataclasses import fields
from math import exp, expm1, fsum, log

import numpy as np

from r134.results.sol_2.api import BP, MONTHLY_THRESHOLD, TOL, Effects, conclusion, dominant
from r134.results.sol_2.stream import PAIRS


BLOCKS = (6, 3, 12)
REPEATS = 10_000
SEED = 1729
COUNTS = {"STRICT": 270, "LATE": 30, "FLAT": 300}
COMPONENTS = tuple(field.name for field in fields(Effects))
CONTRIBUTIONS = ("total", "fee", "equity_share", "selection", "q_first", "r_second", "r_first", "q_second")
GROUPS = ("ALL", "READY", "CASH")


def windows(months, edge):
    strict = [month for month in months if month.end <= edge]
    late = [month for month in months if month.end > edge]
    return {"STRICT": strict, "LATE": late, "FLAT": months}


def sums(rows, pair, names=COMPONENTS):
    return {name: BP * fsum(getattr(month.effects[pair], name) for month in rows) for name in names}


def rollup(period, group, rows, pair, expected, other=0):
    a, b = pair
    left = [month.books[a] for month in rows]
    right = [month.books[b] for month in rows]
    n = len(rows)
    public = expected and (group == "ALL" or n != 1 and other != 1)
    sum_effects = sums(rows, pair)
    direct_left = fsum(book.log_net for book in left)
    direct_right = fsum(book.log_net for book in right)
    max_month_error = BP * max(
        (abs(getattr(row.effects[pair], field)) for row in rows
         for field in ("residual_qr", "residual_rq", "residual_mean")), default=0.0,
    )
    capitals: dict[str, float | None] = dict(left_open_usd=None, right_open_usd=None, left_end_usd=None, right_end_usd=None,
                    capital_residual_bps=None, relative_annual_bp=None)
    reason = None
    if group == "ALL" and n:
        capital_log = log(left[-1].nav_end / left[0].nav_open) - log(right[-1].nav_end / right[0].nav_open)
        residual = sum_effects["total"] - BP * capital_log
        if abs(residual) > BP * TOL:
            reason = "PERIOD_NAV_IDENTITY"
        if n >= 2 and public:
            capitals.update(
                left_open_usd=left[0].nav_open, right_open_usd=right[0].nav_open,
                left_end_usd=left[-1].nav_end, right_end_usd=right[-1].nav_end,
                capital_residual_bps=residual, relative_annual_bp=BP * expm1(capital_log * 12 / n),
            )
    return dict(
        period=period, group=group, pair=f"{a}/{b}", months=n,
        expected_period_months=COUNTS[period],
        status=("STOP" if reason else "UNKNOWN" if not expected else "EMPTY" if not rows else
                "STRICT" if period == "STRICT" else "FLAT"), reason=reason,
        first_signal=rows[0].day if n and group == "ALL" else None,
        last_end=rows[-1].end if n and group == "ALL" else None,
        left_zero_only=sum(x.q == 0 and y.q > 0 for x, y in zip(left, right)),
        right_zero_only=sum(y.q == 0 and x.q > 0 for x, y in zip(left, right)),
        both_zero=sum(x.q == 0 and y.q == 0 for x, y in zip(left, right)),
        left_substitutions=sum(book.substituted for book in left),
        right_substitutions=sum(book.substituted for book in right),
        **{name + "_bps": value if public else None for name, value in sum_effects.items()},
        left_net_change_usd=fsum(item.nav_end - item.nav_open for item in left) if public else None,
        right_net_change_usd=fsum(item.nav_end - item.nav_open for item in right) if public else None,
        left_factor=exp(direct_left) if n and public else None, right_factor=exp(direct_right) if n and public else None,
        relative_factor=exp(direct_left - direct_right) if n and public else None,
        max_month_residual_bps=max_month_error if public else None,
        **capitals,
    )


def decompositions(periods):
    for period, months in periods.items():
        partitions = {
            "ALL": months,
            "READY": [month for month in months if month.ready],
            "CASH": [month for month in months if not month.ready],
        }
        for pair in PAIRS:
            for group in GROUPS:
                sample = partitions[group]
                yield rollup(period, group, sample, pair, len(months) == COUNTS[period], len(months) - len(sample))


def leave_years(period, months, pair) -> Iterator[dict]:
    annual = {}
    for month in months:
        annual.setdefault(month.end[:4], []).append(month)
    total = sums(months, pair, CONTRIBUTIONS)
    for year, rows in annual.items():
        excluded = sums(rows, pair, CONTRIBUTIONS)
        remaining = {name: total[name] - excluded[name] for name in CONTRIBUTIONS}
        visible = len(months) == COUNTS[period] and len(rows) > 1 and len(months) - len(rows) > 1
        yield dict(
            period=period, pair="/".join(pair), year=int(year), months=len(rows),
            first_end=rows[0].end, last_end=rows[-1].end,
            remaining_months=len(months) - len(rows),
            **{"year_" + key + "_bps": value if visible else None for key, value in excluded.items()},
            **{"without_" + key + "_bps": value if visible else None for key, value in remaining.items()},
            switches_sign=(total["total"] * remaining["total"] < 0) if visible else None,
            status="OK" if visible else "UNKNOWN",
        )


def yearly(periods):
    for period, rows in periods.items():
        for pair in PAIRS:
            yield from leave_years(period, rows, pair)


def block_indices(n, length, repeats, rng):
    n_starts = (n + length - 1) // length
    starts = rng.integers(0, n, size=(repeats, n_starts))
    blocks = (starts[:, :, None] + np.arange(length)) % n
    return blocks.reshape(repeats, -1)[:, :n]


def percentile(values, indices):
    bootstrap_means = np.mean(np.asarray(values, dtype=np.float64)[indices], axis=1)
    lo, hi = np.quantile(bootstrap_means, (0.025, 0.975), method="linear")
    return float(lo), float(hi)


def intervals(periods):
    for period in ("STRICT", "FLAT"):
        months = periods[period]
        n = len(months)
        for length in BLOCKS:
            complete = n == COUNTS[period]
            indices = block_indices(n, length, REPEATS, np.random.default_rng(SEED)) if complete else None
            for pair in PAIRS:
                point = lo = hi = None
                status = "UNKNOWN"
                if indices is not None:
                    values = [row.effects[pair].total for row in months]
                    point = fsum(values) / len(values)
                    lo, hi = percentile(values, indices)
                    status = conclusion(point, lo, hi)
                yield dict(
                    period=period, pair="/".join(pair), block_months=length, observed_months=n,
                    expected_months=COUNTS[period], repeats=REPEATS if complete else 0, seed=SEED,
                    mean_bps=None if point is None else point * BP, lower_bps=None if lo is None else lo * BP,
                    upper_bps=None if hi is None else hi * BP, threshold_bps=MONTHLY_THRESHOLD * BP,
                    growth_rule=status,
                )


def priority(rows):
    sample = next(row for row in rows if (row["period"], row["group"], row["pair"]) == ("STRICT", "ALL", "B/H"))
    if sample["status"] != "STRICT":
        return dict(average="UNKNOWN", q_then_r="UNKNOWN", r_then_q="UNKNOWN", stable=None)
    mean = dominant(sample["equity_share_bps"], sample["selection_bps"])
    qr = dominant(sample["q_first_bps"], sample["r_second_bps"])
    rq = dominant(sample["q_second_bps"], sample["r_first_bps"])
    return dict(average=mean, q_then_r=qr, r_then_q=rq, stable=mean == qr == rq)


def year_overview(rows):
    answer = []
    for period in COUNTS:
        for a, b in PAIRS:
            label = f"{a}/{b}"
            chosen = [row for row in rows if row["period"] == period and row["pair"] == label and row["status"] == "OK"]
            low = min(chosen, key=lambda row: row["year_total_bps"], default=None)
            high = max(chosen, key=lambda row: row["year_total_bps"], default=None)
            answer.append(dict(period=period, pair=label,
                               reversal_years=[row["year"] for row in chosen if row["switches_sign"]],
                               smallest_year=low, largest_year=high))
    return answer
