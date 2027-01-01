"""Минимальный внешний взнос при заданных продажах и переоценке"""

from fractions import Fraction
from math import ceil

from r196 import feed


def _deficits(point, r):
    nav, equity, values = (point[key] for key in ("nav", "equity", "values"))
    independent = {
        key: -Fraction(margin, feed.DEN * (4 if key == "TOTAL" else 1))
        for key, margin in point["margins"].items()
    }
    spot = {key: Fraction(10 * value - nav) for key, value in values.items()}
    spot["TOTAL"] = Fraction(5 * equity, 4) - nav
    single = {
        key: spot[key] + Fraction(9 * r * value, feed.DEN)
        for key, value in values.items()
    }
    single["TOTAL"] = independent["TOTAL"]
    return independent, spot, single


def _threshold(deficits):
    return max(Fraction(0), *deficits.values())


def _deposit(threshold):
    return ceil(threshold / feed.CENT) * feed.CENT


def _ratio(value):
    return {"numerator": value.numerator, "denominator": value.denominator}


def _previous_cent(s, rule, r, x, deposit):
    if deposit == 0:
        return None
    smaller = deposit - feed.CENT
    evaluation = feed.evaluate(s, rule, r, x, smaller)
    violations = {key: value for key, value in sorted(evaluation["margins"].items()) if value < 0}
    feed.require(bool(violations), "последний цент")
    return {"deposit": smaller, "violations": violations}


def funding(s, rule, r, x):
    """Вернуть минимальный внешний взнос в целых центах"""
    try:
        feed.validate(s, rule, r)
        feed.sells(s, x)
        point = feed.evaluate(s, rule, r, x)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return dict.fromkeys(("deposit", "spot_deposit", "single_deposit", "binding", "exit_ok")) | {
                "status": "UNKNOWN", "reason": reason,
            }
        raise

    independent, spot, single = _deficits(point, r)
    needed, spot_needed, single_needed = map(_threshold, (independent, spot, single))
    deposit, spot_deposit, single_deposit = map(_deposit, (needed, spot_needed, single_needed))
    at_deposit = feed.evaluate(s, rule, r, x, deposit) if deposit else point
    feed.require(at_deposit["nav"] > 0 and min(at_deposit["margins"].values()) >= 0, "достаточность взноса")
    return {
        "status": "PASS",
        "deposit": deposit,
        "spot_deposit": spot_deposit,
        "single_deposit": single_deposit,
        "binding": sorted(key for key, deficit in independent.items() if deficit == needed),
        "exit_ok": point["exit_ok"],
        "protection_deposit": deposit - spot_deposit,
        "single_protection_deposit": single_deposit - spot_deposit,
        "denominator_addition": deposit - single_deposit,
        "continuous_threshold": {
            "independent": _ratio(needed),
            "spot": _ratio(spot_needed),
            "single": _ratio(single_needed),
        },
        "at_deposit": {
            "nav": at_deposit["nav"],
            "cash": s["cash"] + deposit,
            "margins": at_deposit["margins"],
        },
        "previous_cent": _previous_cent(s, rule, r, x, deposit),
        "turnover": point["turnover"],
        "loss": point["loss"],
    }


def _maximum(rows, field):
    if not rows:
        return None
    key, row = min(rows, key=lambda item: (-item[1][field], item[0]))
    return {"key": key, "amount": row[field]}


def _mode_summary(cases, mode):
    rows = [(key, case[mode]) for key, case in cases.items() if case[mode]["status"] == "PASS"]
    return {
        "known": len(rows),
        "positive_spot": sum(row["spot_deposit"] > 0 for _, row in rows),
        "positive_deposit": sum(row["deposit"] > 0 for _, row in rows),
        "positive_protection": sum(row["protection_deposit"] > 0 for _, row in rows),
        "understated_by_single": sum(row["denominator_addition"] > 0 for _, row in rows),
        "exit_failures": sum(not row["exit_ok"] for _, row in rows),
        "max_deposit": _maximum(rows, "deposit"),
        "max_protection_deposit": _maximum(rows, "protection_deposit"),
        "max_denominator_addition": _maximum(rows, "denominator_addition"),
    }


def _scope(cases):
    pairs = [case for case in cases.values() if all(case[m]["status"] == "PASS" for m in ("required", "base"))]
    return {
        "scenarios": len(cases),
        "paired": len(pairs),
        "base_lower": sum(case["base"]["deposit"] < case["required"]["deposit"] for case in pairs),
        "base_equal": sum(case["base"]["deposit"] == case["required"]["deposit"] for case in pairs),
        "base_higher": sum(case["base"]["deposit"] > case["required"]["deposit"] for case in pairs),
        **{mode: _mode_summary(cases, mode) for mode in ("required", "base")},
    }


def study():
    """Сравнить обязательные выходы и планы R195 на четырех радиусах"""
    cases, by_radius = {}, {r: {} for r in feed.RADII}
    for key, s, rule, r, base in feed.cases():
        feed.require(key not in cases, "повтор случая")
        result = {
            "required": funding(s, rule, r, feed.required(s, rule)),
            "base": funding(s, rule, r, base),
        }
        cases[key] = by_radius[r][key] = result
    feed.require(len(cases) == 72, "число случаев")
    return {
        "cases": cases,
        "summary": {
            "all": _scope(cases),
            "by_radius": {str(r): _scope(rows) for r, rows in by_radius.items()},
        },
    }
