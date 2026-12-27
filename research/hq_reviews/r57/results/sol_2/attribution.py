from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction


from ledger import MODES, PAIRS, PERIODS, RATES, SCOPE, joint_status, require


COMPONENTS = ("price", "income", "charge")
DIGITS = Decimal("0.000000000001")


def component_gaps(left, right):
    return {
        "price": left["price_micro"] - right["price_micro"],
        "income": left["income_micro"] - right["income_micro"],
        "charge": right["charge_micro"] - left["charge_micro"],
    }


def d(value):
    ratio = Fraction(value)
    return Decimal(ratio.numerator) / ratio.denominator


def log_average(ratio):
    return d(ratio).ln() * 5000


def scale(left, right):
    require(left > 0 and right > 0, "Неположительная стоимость в логарифмах")
    if left == right:
        return Decimal(5000) / left
    return log_average(Fraction(left, right)) / (left - right)


def fmt(value):
    rounded = value.quantize(DIGITS, rounding=ROUND_HALF_EVEN)
    return rounded if rounded else rounded.copy_abs()


def projections(factor, components):
    return {name: factor * value for name, value in components.items()}


def add_parts(x, y):
    return {name: x[name] + y[name] for name in COMPONENTS}


def row_base(pair, fee, mode):
    return {"pair": pair, "fee_bp": fee, "mode": mode, "scope": SCOPE}


def sign(value):
    return (value > 0) - (value < 0)


def masks_for(components):
    sizes = 1 << len(COMPONENTS)
    values = {
        mask: sum(components[k] for i, k in enumerate(COMPONENTS) if mask & (1 << i))
        for mask in range(sizes)
    }
    return values


def matching_masks(values, opening):
    target = sign(values[max(values)] + opening)
    matching = {mask for mask, value in values.items() if target and sign(value + opening) == target}
    minimal = {mask for mask in matching
               if not any(other != mask and other & mask == other for other in matching)}
    minimum_size = min((m.bit_count() for m in minimal), default=None)
    return target, matching, minimal, minimum_size


def label_mask(mask):
    return "+".join(k.upper() for i, k in enumerate(COMPONENTS) if mask & (1 << i)) or "NONE"


def partial_signs(base, period, gaps, opening, closing, status):
    values = masks_for(gaps)
    target, matching, minimal, minimum_size = matching_masks(values, 0)
    end_sign, closing_matches, closing_minimal, closing_size = matching_masks(values, opening)
    partition = []
    for mask, value in values.items():
        partition.append({
            **base, "period": period, "mask": mask, "components": label_mask(mask),
            "delta_micro": value, "delta_sign": sign(value),
            "actual_period_sign": target, "actual_start_gap_micro": opening,
            "actual_end_gap_micro": closing, "result_with_start_gap_micro": opening + value,
            "matches_period_strict_sign": "YES" if mask in matching else "NO",
            "inclusion_minimal": "YES" if mask in minimal else "NO",
            "minimum_size": "YES" if mask in minimal and mask.bit_count() == minimum_size else "NO",
            "actual_end_sign": end_sign,
            "matches_end_strict_sign": "YES" if mask in closing_matches else "NO",
            "end_inclusion_minimal": "YES" if mask in closing_minimal else "NO",
            "status": status,
        })
    summary = {
        **base, "period": period, **{f"{name}_micro": value for name, value in gaps.items()},
        "actual_period_delta_micro": sum(gaps.values()), "actual_period_sign": target,
        "actual_start_gap_micro": opening, "actual_end_gap_micro": closing,
        "negative_masks": sum(v < 0 for v in values.values()), "zero_masks": sum(v == 0 for v in values.values()),
        "positive_masks": sum(v > 0 for v in values.values()), "minimum_count": minimum_size if target else "",
        "inclusion_minimal_sets": " ".join(label_mask(m) for m in sorted(minimal)),
        "smallest_sets": " ".join(label_mask(m) for m in sorted(minimal) if m.bit_count() == minimum_size),
        "actual_end_sign": end_sign,
        "end_minimum_count": closing_size if end_sign else "",
        "end_inclusion_minimal_sets": " ".join(label_mask(m) for m in sorted(closing_minimal)),
        "end_smallest_sets": " ".join(label_mask(m) for m in sorted(closing_minimal) if m.bit_count() == closing_size),
        "status": status,
    }
    return partition, summary


def compare_accounts(accounts):
    index = {(r["model"], r["fee_bp"], r["mode"], r["period"]): r for r in accounts}
    attribution, temporal, combinations, sign_summaries = [], [], [], []
    with localcontext() as ctx:
        ctx.prec = 70
        ctx.rounding = ROUND_HALF_EVEN
        practical = log_average(Fraction(201, 200)) / 6
        for left, right in PAIRS:
            for fee in RATES:
                for mode in MODES:
                    l = {p: index[left, fee, mode, p] for p in PERIODS}
                    r = {p: index[right, fee, mode, p] for p in PERIODS}
                    gaps = {p: component_gaps(l[p], r[p]) for p in PERIODS}
                    whole_scale = scale(l["WHOLE"]["end_micro"], r["WHOLE"]["end_micro"])
                    january_scale = scale(l["JAN"]["end_micro"], r["JAN"]["end_micro"])
                    full = projections(whole_scale, gaps["WHOLE"])
                    past = projections(january_scale, gaps["JAN"])
                    carry = projections(whole_scale - january_scale, gaps["JAN"])
                    final_ratio = Fraction(l["WHOLE"]["end_micro"], r["WHOLE"]["end_micro"])
                    base = row_base(f"{left}-{right}", fee, mode)
                    for period in PERIODS:
                        opening = l[period]["start_micro"] - r[period]["start_micro"]
                        closing = l[period]["end_micro"] - r[period]["end_micro"]
                        money = gaps[period]
                        require(sum(money.values()) == closing - opening, f"Мост денежной разности {base} {period}")
                        status = joint_status(l[period]["status"], r[period]["status"])
                        end_scale = projections(whole_scale, money)
                        if period == "JAN":
                            new, prior = past, projections(Decimal(0), money)
                            chain = past
                        elif period == "FEB":
                            new, prior = end_scale, carry
                            chain = add_parts(new, prior)
                            require(all(abs(chain[k] - (full[k] - past[k])) < Decimal("1e-60")
                                        for k in COMPONENTS), f"Временной мост {base}")
                        else:
                            new, prior, chain = full, projections(Decimal(0), money), full
                        rolling = log_average(Fraction(l[period]["end_micro"] * r[period]["start_micro"],
                                                       r[period]["end_micro"] * l[period]["start_micro"]))
                        require(abs(sum(chain.values()) - rolling) < Decimal("1e-60"),
                                f"Разность месячных логарифмов {base} {period}")
                        for method, projected in (("END_SCALE", end_scale), ("BOUNDARY_CHAIN", chain)):
                            attribution.append({
                                **base, "period": period, "method": method,
                                **{f"{k}_micro": v for k, v in money.items()},
                                **{f"{k}_bp": fmt(v) for k, v in projected.items()},
                                "mean_bp": fmt(sum(projected.values())),
                                "period_delta_micro": closing - opening,
                                "start_gap_micro": opening, "end_gap_micro": closing,
                                "practical_threshold_bp": fmt(practical),
                                "full_mean_above_threshold": "YES" if final_ratio ** 6 > Fraction(201, 200) else "NO",
                                "status": status,
                            })
                        if period != "WHOLE":
                            temporal.append({
                                **base, "period": period,
                                **{f"new_{k}_bp": fmt(v) for k, v in new.items()},
                                **{f"prior_reweight_{k}_bp": fmt(v) for k, v in prior.items()},
                                "new_flow_mean_bp": fmt(sum(new.values())),
                                "prior_reweight_mean_bp": fmt(sum(prior.values())),
                                "boundary_chain_mean_bp": fmt(rolling),
                                "actual_month_log_gap_bp": fmt(2 * rolling),
                                "cumulative_at_start_mean_bp": fmt(log_average(Fraction(
                                    l[period]["start_micro"], r[period]["start_micro"]))),
                                "cumulative_at_end_mean_bp": fmt(log_average(Fraction(
                                    l[period]["end_micro"], r[period]["end_micro"]))),
                                "status": status,
                            })
                        masks, summary = partial_signs(base, period, money, opening, closing, status)
                        combinations.extend(masks)
                        sign_summaries.append(summary)
    return {
        "attribution.csv": attribution, "time_bridge.csv": temporal,
        "component_sets.csv": combinations, "sign_summary.csv": sign_summaries,
    }
