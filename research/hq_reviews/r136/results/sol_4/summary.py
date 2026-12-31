"""Открытые агрегаты разовых проверок"""

from math import fsum

from r136 import feed
from r136.results.sol_4.api import TOL
from r136.results.sol_4.calc import CHECK_SHIFT, CONTROLS, SHIFTS

MIN_SUPPORT = 5


def bp(rate):
    return round(rate * 10_000)


def sign(value):
    return (value > 0) - (value < 0)


def regime(fraction):
    return 0 if fraction == 0 else 2 if fraction == 1 else 1


class Means:
    """Скрыть малый вклад и малую разность уже опубликованных средних"""

    def __init__(self):
        self.released = []

    def release(self, values, units=1):
        values = tuple(values)
        known = sum(x is not None for x in values)
        nonzero = sum(x is not None and abs(x) > TOL for x in values)
        if nonzero < MIN_SUPPORT:
            return None, nonzero
        raw = tuple(0.0 if x is None else x for x in values)
        for previous, n in self.released:
            difference = sum(abs(a - b) > TOL for a, b in zip(raw, previous, strict=True))
            normalized = sum(abs(a * n - b * known) > TOL * max(n, known)
                             for a, b in zip(raw, previous, strict=True))
            if 0 < difference < MIN_SUPPORT or 0 < normalized < MIN_SUPPORT:
                return None, nonzero
        self.released.append((raw, known))
        return round(units * fsum(raw) / known, 8), nonzero


def differences(group, rate):
    points = [month[rate] for month in group]
    base = [month[feed.BASE] for month in group]
    ready = [(p, b) for p, b in zip(points, base, strict=True) if p["ready"] and b["ready"]]
    relevant = [(p, b) for p, b in ready if min(p["optional"], b["optional"]) > 0]
    weight_gaps = [
        max((abs(a - c) for a, c in zip(p["weights"], b["weights"], strict=True)), default=0.0)
        for p, b in ready
    ]
    rows = {
        "rate_bp": bp(rate), "dates": len(points), "ready_dates": len(ready),
        "optional_dates": sum(p["optional"] > 0 for p in points),
        "optional_near_zero_dates": sum(0 < p["optional"] <= TOL for p in points),
        "sign_comparable_dates": len(relevant),
        "lambda_changed": sum(p["lambda"] != b["lambda"] for p, b in relevant),
        "lambda_small_change": sum(0 < abs(p["lambda"] - b["lambda"]) <= TOL for p, b in relevant),
        "regime_changed": sum(regime(p["lambda"]) != regime(b["lambda"]) for p, b in relevant),
        "weights_changed": sum(gap > 0 for gap in weight_gaps),
        "weights_small_change": sum(0 < gap <= TOL for gap in weight_gaps),
        "scale_cut_dates": sum(p["target_scale_cut"] > 0 for p, _ in ready),
        "scale_changed": sum(abs(p["target_scale_cut"] - b["target_scale_cut"]) > TOL for p, b in ready),
    }
    for field in ("dh", "db"):
        rows[field + "_sign_changed"] = sum(sign(p[field]) != sign(b[field]) for p, b in relevant)
        rows[field + "_sign_reversed"] = sum(sign(p[field]) * sign(b[field]) == -1 for p, b in relevant)
        rows[field + "_near_zero_changed"] = sum(
            sign(p[field]) != sign(b[field]) and min(abs(p[field]), abs(b[field])) <= TOL
            for p, b in relevant
        )
    for name in CONTROLS:
        gaps = [p["growth"][name] for p in points]
        rows[f"growth_{name}_known"] = sum(g is not None for g in gaps)
    return rows, points


def tariff_rows(strict, late, public):
    strict_rows, late_rows = [], []
    for rate in feed.RATES:
        row, points = differences(strict, rate)
        pairs = row["sign_comparable_dates"]
        for field in ("dh", "db"):
            row[field + "_sign_change_pct"] = round(100 * row[field + "_sign_changed"] / pairs, 8) if pairs else None
        numeric = {
            "mean_target_pct_of_nav": ([p["target_stock"] if p["ready"] else None for p in points], 100),
            "mean_rescale_pct_of_target": ([p["target_scale_cut"] if p["ready"] else None for p in points], 100),
            "mean_optional_available_pct_of_nav": ([p["optional"] for p in points], 100),
            "mean_optional_used_pct_of_nav": ([p["optional_used"] for p in points], 100),
            "mean_optional_saved_pct_of_nav": ([p["optional_saved"] for p in points], 100),
            "mean_fee_saved_bp_of_nav": ([p["optional_saved"] * rate for p in points], 10_000),
        }
        for name in CONTROLS:
            numeric[f"mean_growth_vs_{name}_log_bp"] = ([p["growth"][name] for p in points], 10_000)
        for key, (values, scale) in numeric.items():
            row[key], row[key + "_nonzero_dates"] = public.release(values, scale)
        strict_rows.append(row)

        row, points = differences(late, rate)
        for name in CONTROLS:
            values = [p["growth"][name] for p in points if p["growth"][name] is not None]
            row[f"growth_vs_{name}_sign"] = (
                ("NEGATIVE", "ZERO", "POSITIVE")[1 + sign(fsum(values))] if values else "UNKNOWN"
            )
        late_rows.append(row)
    return strict_rows, late_rows


def stress_rows(period, dates):
    counts, paired = [], []
    for shifted_bp in SHIFTS:
        shift = shifted_bp / 10_000
        for name in feed.RULES:
            snapshots = [item["stressed"][name] for item in dates]
            traded = [item["orders"][name].turnover > 0 for item in dates]
            row = {
                "period": period, "rule": name, "shift_bp": shifted_bp, "dates": len(dates),
                "trade_dates": sum(traded),
            }
            for field in ("cash", "total", "issue", "exposure", "joint"):
                row[field + "_passes"] = sum(getattr(x[0], field) >= shift for x in snapshots)
                row[field + "_zero_band_passes"] = sum(getattr(x[1], field) >= shift for x in snapshots)
            row["joint_passes_with_trades"] = sum(
                active and x[0].joint >= shift for active, x in zip(traded, snapshots, strict=True)
            )
            row["cash_pass_joint_fail"] = row["cash_passes"] - row["joint_passes"]
            row["joint_zero_dates"] = sum(x[0].joint == 0 for x in snapshots) if shifted_bp == 1 else None
            row["small_positive_joint_zeroed"] = (
                sum(x[0].joint > 0 and x[1].joint == 0 for x in snapshots) if shifted_bp == 1 else None
            )
            row["direct_borderline_10_bp"] = sum(x[2][1] for x in snapshots) if shifted_bp == 10 else None
            row["direct_disagreements_10_bp"] = sum(x[2][2] for x in snapshots) if shifted_bp == 10 else None
            counts.append(row)
        full = [item["stressed"]["full"][0].joint >= shift for item in dates]
        robust = [item["stressed"]["robust"][0].joint >= shift for item in dates]
        pairs = tuple(zip(full, robust, strict=True))
        paired.append({
            "period": period, "shift_bp": shifted_bp, "dates": len(dates),
            "both_pass": pairs.count((True, True)), "only_full": pairs.count((True, False)),
            "only_robust": pairs.count((False, True)), "neither": pairs.count((False, False)),
        })
    return counts, paired


def cost_rows(dates, public):
    """Расходы на исполнение только на пакетах, которые проходят стресс"""
    results = []
    for comparison in ("robust_pass", "both_pass"):
        full_cost, robust_cost, fee_saved, net_saving = [], [], [], []
        accepted = 0
        for item in dates:
            orders, tested = item["orders"], item["stressed"]
            full, robust = orders["full"], orders["robust"]
            full_ok = tested["full"][0].joint >= CHECK_SHIFT
            robust_ok = tested["robust"][0].joint >= CHECK_SHIFT
            admitted = full.turnover > 0 and robust_ok and (comparison == "robust_pass" or full_ok)
            accepted += int(admitted)
            base_fee = fsum((full.fee, -robust.fee))
            extra_full = full.execution_slope * CHECK_SHIFT
            extra_robust = robust.execution_slope * CHECK_SHIFT
            full_cost.append(extra_full if admitted and comparison == "both_pass" else None)
            robust_cost.append(extra_robust if admitted else None)
            fee_saved.append(base_fee if admitted else None)
            net_saving.append(fsum((base_fee, extra_full, -extra_robust))
                              if admitted and comparison == "both_pass" else None)
        report = {"sample": comparison, "shift_bp": bp(CHECK_SHIFT), "dates": accepted}
        fields = (
            ("mean_robust_extra_bp_of_nav", robust_cost), ("mean_mark_fee_saved_bp_of_nav", fee_saved),
            ("mean_full_extra_bp_of_nav", full_cost), ("mean_both_cost_saving_bp_of_nav", net_saving),
        )
        for field, values in fields:
            report[field], report[field + "_nonzero_dates"] = public.release(values, 10_000)
        results.append(report)
    return results
