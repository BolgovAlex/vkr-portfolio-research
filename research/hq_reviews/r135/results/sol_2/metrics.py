"""Парные денежные сводки и круговые месячные блоки R135"""

from math import fsum

import numpy as np

from r135.results.sol_2.stream import METRICS, PAIRS, TRANSFER


BP = 10_000
SEED = 1729
REPEATS = 10_000
BLOCKS = (6, 3, 12)
COUNTS = {"STRICT": 270, "LATE": 30, "FULL": 300}
TRANSFER_COUNTS = {"STRICT": 270, "LATE": 29, "FULL": 299}
INTERVAL_METRICS = ("lost_value", "lost_mass", "growth")
PRIMARY = ("logit", "low_vol")


def windows(rows, strict_end):
    return {
        "STRICT": [row for row in rows if row.end <= strict_end],
        "LATE": [row for row in rows if row.end > strict_end],
        "FULL": rows,
    }


def calendar(rows, metric):
    return [row for row in rows if metric not in TRANSFER or row.next_ready is not None]


def expected_count(period, metric):
    return (TRANSFER_COUNTS if metric in TRANSFER else COUNTS)[period]


def points(rows, pair, metric):
    paired = []
    for row in rows:
        event = row.effects.get(pair)
        if event is not None and (value := event.values[metric]) is not None:
            paired.append((row, event, value))
    return paired


def mean(values):
    return fsum(values) / len(values) if values else None


def sign(values):
    if not values:
        return "UNKNOWN"
    total = fsum(values)
    return "NEGATIVE" if total < 0 else "POSITIVE" if total > 0 else "ZERO"


def thin(pairs):
    return 0 < sum(value != 0 for _, _, value in pairs) < 3


def money_stat(pairs, metric):
    if not pairs or metric == "growth":
        return None
    return fsum(value * row.nav_h for row, _, value in pairs)


def restricted_control(periods):
    """Пересечение масок трех пар может раскрыть одиночное наблюдение"""
    triangle = (("logit", "low_vol"), ("low_vol", "keep"), ("logit", "keep"))
    hidden = {}
    for metric in METRICS:
        unavailable = set()
        for period, rows in periods.items():
            unmatched_nonzero = 0
            for row in calendar(rows, metric):
                if not all(pair in row.effects for pair in triangle):
                    continue
                values = [row.effects[pair].values[metric] for pair in triangle]
                if None in values and any(value is not None and value != 0 for value in values):
                    unmatched_nonzero += 1
            if 0 < unmatched_nonzero < 3:
                unavailable.update((period, "FULL"))
        hidden[metric] = unavailable
    return hidden


def _for_output(periods, pair, metric, hidden=None):
    """Перекрывающиеся итоги не раскрывают малую группу по разности"""
    known = {period: points(calendar(rows, metric), pair, metric) for period, rows in periods.items()}
    protected = {period for period in ("STRICT", "LATE") if thin(known[period])}
    if protected:
        protected.add("FULL")
    if pair == ("low_vol", "keep") and hidden is not None:
        protected.update(hidden[metric])
    subgroup_protected = any(
        thin([item for item in known[period] if (item[0].next_ready is False) == refusal])
        for period in ("STRICT", "LATE", "FULL") for refusal in (False, True)
    )
    return known, protected, subgroup_protected


def summaries(periods):
    hidden = restricted_control(periods)
    for pair in PAIRS:
        for metric in METRICS:
            known, protected, _ = _for_output(periods, pair, metric, hidden)
            for period, rows in periods.items():
                axis = calendar(rows, metric)
                eligible = [row for row in axis if pair in row.effects]
                observed = known[period]
                values = [value for _, _, value in observed]
                complete = len(rows) == COUNTS[period]
                open_values = complete and period not in protected and bool(values)
                show = "OK" if open_values else "COUNTS_AND_SIGN" if complete and observed else "UNKNOWN"
                marked = sum(event.distinct for _, event, _ in observed)
                yield dict(
                    period=period, pair="/".join(pair), metric=metric, calendar_months=expected_count(period, metric),
                    observed_calendar_months=len(axis), forecast_months=len(eligible), pairs=len(observed),
                    unavailable_in_forecast=len(eligible) - len(observed), support_observed=bool(observed), status=show,
                    reason=("MASK_TRIANGLE" if pair == ("low_vol", "keep") and period in hidden[metric]
                            else "SMALL_GROUP" if period in protected else None),
                    mean_bps=None if not open_values else BP * fsum(values) / len(values),
                    sum_bps=None if not open_values else BP * fsum(values),
                    sum_usd=money_stat(observed, metric) if open_values else None,
                    nav_h_sum_usd=fsum(row.nav_h for row, _, _ in observed) if open_values else None,
                    effect_sign=sign(values), distinct_pairs=marked,
                    distinct_share=marked / len(observed) if observed else None,
                    incoming_flat_pairs=sum(row.prior == "FLAT" for row, _, _ in observed),
                    positive_months=sum(value > 0 for value in values),
                    negative_months=sum(value < 0 for value in values), zero_months=sum(value == 0 for value in values),
                    mean_negative_part_bps=(BP * fsum(max(-v, 0) for v in values) / len(values)
                                            if open_values and metric == "simple" else None),
                    worst_drop_bps=(BP * max(0.0, -min(values)) if open_values and metric == "simple" else None),
                )


def by_next(periods):
    hidden = restricted_control(periods)
    for pair in PAIRS:
        for metric in METRICS:
            known, protected, suppressed = _for_output(periods, pair, metric, hidden)
            for period, rows in periods.items():
                observed = known[period]
                groups = dict(
                    COMMON_REFUSAL=[p for p in observed if p[0].next_ready is False],
                    OTHER=[p for p in observed if p[0].next_ready is not False],
                    NEXT_READY_SIGN=[p for p in observed if p[0].next_ready is True],
                )
                for name, group in groups.items():
                    values = [value for _, _, value in group]
                    public = (name != "NEXT_READY_SIGN" and len(rows) == COUNTS[period]
                              and period not in protected and not suppressed and bool(group))
                    yield dict(
                        period=period, pair="/".join(pair), metric=metric, group=name, pairs=len(group),
                        effect_sign=sign(values),
                        sum_bps=BP * fsum(values) if public else None,
                        mean_bps=BP * fsum(values) / len(values) if public else None,
                        sum_usd=money_stat(group, metric) if public else None,
                        release="NUMERIC" if public else "COUNTS_AND_SIGN" if values else "EMPTY",
                    )


def movement(periods):
    for period, months in periods.items():
        for pair in PAIRS:
            actions = [row.effects[pair] for row in months if pair in row.effects]
            n = len(actions)
            distinct = sum(e.distinct for e in actions)
            yield dict(
                period=period, pair="/".join(pair), forecast_months=n,
                left_moved=sum(e.left_move > 0 for e in actions),
                right_moved=sum(e.right_move > 0 for e in actions),
                either_moved=sum(e.left_move > 0 or e.right_move > 0 for e in actions),
                both_unchanged=sum(e.left_move == 0 and e.right_move == 0 for e in actions),
                same_final_weights=n - distinct, distinct=distinct, distinct_share=distinct / n if n else None,
                left_small=sum(0 < e.left_move <= 1e-10 for e in actions),
                right_small=sum(0 < e.right_move <= 1e-10 for e in actions),
            )


def block_indices(n, length, repeats, rng):
    n_blocks = (n + length - 1) // length
    starts = rng.integers(0, n, size=(repeats, n_blocks))
    circular = (starts[:, :, None] + np.arange(length)) % n
    return circular.reshape(repeats, -1)[:, :n]


def masked_interval(values, indices):
    """Непригодные пары остаются внутри блока, но не в знаменателе"""
    valid = np.array([v is not None for v in values])
    numeric = np.array([0.0 if v is None else v for v in values], dtype=np.float64)
    counts = valid[indices].sum(axis=1)
    included = counts > 0
    kept = int(included.sum())
    if not kept:
        return None, None, 0
    sums = numeric[indices].sum(axis=1, dtype=np.float64)
    replicates = sums[included] / counts[included]
    lo, hi = np.quantile(replicates, (0.025, 0.975), method="linear")
    return float(lo), float(hi), kept


def intervals(periods):
    privacy = {(pair, metric): _for_output(periods, pair, metric)[1] for pair in PAIRS[:3]
               for metric in INTERVAL_METRICS}
    for period, rows in periods.items():
        for length in BLOCKS:
            index_cache = {}
            for pair in PAIRS[:3]:
                for metric in INTERVAL_METRICS:
                    axis = calendar(rows, metric)
                    n = expected_count(period, metric)
                    values = [r.effects[pair].values[metric] if pair in r.effects else None for r in axis]
                    supported = [v for v in values if v is not None]
                    enabled = len(axis) == n and len(rows) == COUNTS[period] and period not in privacy[pair, metric]
                    lo = hi = None
                    used = 0
                    if enabled and supported:
                        if n not in index_cache:
                            index_cache[n] = block_indices(n, length, REPEATS, np.random.default_rng(SEED))
                        lo, hi, used = masked_interval(values, index_cache[n])
                    yield dict(
                        period=period, pair="/".join(pair), metric=metric, block_months=length, calendar_months=n,
                        observed_calendar_months=len(axis), pairs=len(supported), repeats=REPEATS if enabled else 0,
                        effective_repeats=used, empty_repeats=REPEATS - used if enabled else None, seed=SEED,
                        mean_bps=BP * fsum(supported) / len(supported) if supported and enabled else None,
                        lower_bps=None if lo is None else lo * BP, upper_bps=None if hi is None else hi * BP,
                        status="OK" if used else "COUNTS_AND_SIGN" if supported and not enabled else "UNKNOWN",
                    )


def decision(stats, ci):
    rows = {(row["pair"], row["metric"]): row for row in stats if row["period"] == "STRICT"}
    price = next(row for row in ci if (
        row["period"], row["pair"], row["metric"], row["block_months"]
    ) == ("STRICT", "logit/low_vol", "lost_value", 6))
    upper = price["upper_bps"]
    mass = rows["logit/low_vol", "lost_mass"]["mean_bps"]
    growth = {control: rows[f"logit/{control}", "growth"]["mean_bps"] for control in ("low_vol", "keep")}
    mechanism = "UNKNOWN"
    if upper is not None and mass is not None:
        mechanism = "SUPPORTED" if upper < 0 and mass < 0 else "NOT_CONFIRMED"
    if any(value is not None and value < 0 for value in growth.values()):
        economics = "REJECT"
    elif mechanism == "UNKNOWN" or any(value is None for value in growth.values()):
        economics = "UNKNOWN"
    else:
        economics = "CANDIDATE" if mechanism == "SUPPORTED" else "NOT_CONFIRMED"
    return dict(mechanism=mechanism, economics=economics, upper_value_bps=upper, mass_bps=mass,
                growth_bps=growth)
