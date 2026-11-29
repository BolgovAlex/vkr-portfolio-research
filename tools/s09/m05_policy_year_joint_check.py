"""Проверить общее утверждение о лимитах в двух сценарных законах М05."""

from fractions import Fraction
from hashlib import sha256
import json
from math import comb, isfinite

from tools.s09.m05_policy_year_scale_audit import METHODS, PROFILES, SCALE, load_archive, read


WIDTHS = (21, 63)
YEARS = 299
CAPITAL = 100_000
SIGNIFICANCE = Fraction(1, 20)


def binomial_left_tail(n, k, p):
    return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))


def check():
    receipts = []
    results = []
    decision_p_values = []
    for width in WIDTHS:
        report = SCALE / f"width_{width}_n{YEARS}.json"
        summary = read(report)
        years = load_archive(summary)
        if (summary["width"] != width or len(years) != YEARS
                or any(year["task"]["index"] != i or year["task"]["width"] != width
                       for i, year in enumerate(years))):
            raise ValueError("Требуется полный заранее заданный набор путей")
        receipts.append({"file": report.name, "sha256": sha256(report.read_bytes()).hexdigest()})
        for profile, (alpha, limit) in PROFILES.items():
            for method in METHODS:
                accounts = [year["profiles"][profile][method] for year in years]
                if any(not a["completed"] or a["stop"] is not None or len(a["nav_usd"]) != 253
                       or a["nav_usd"][0] != CAPITAL or not isfinite(a["nav_usd"][-1])
                       for a in accounts):
                    raise ValueError(f"Неполный счет: {width}, {profile}, {method}")
                exceedances = sum(CAPITAL - a["nav_usd"][-1] > limit for a in accounts)
                p_value = binomial_left_tail(YEARS, exceedances, 1 - Fraction(str(alpha)))
                decision_p_values.append(p_value)
                results.append({
                    "block_sessions": width, "profile": profile, "policy": method,
                    "quantile_level": alpha, "limit_usd": limit, "exceedances": exceedances,
                    "p_value": float(p_value), "passes": p_value <= SIGNIFICANCE,
                })
    joint = max(decision_p_values)
    return {
        "paths_per_law": YEARS, "significance": float(SIGNIFICANCE), "inputs": receipts,
        "joint_p_value": float(joint), "all_limits_confirmed": joint <= SIGNIFICANCE,
        "components": results,
    }


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
