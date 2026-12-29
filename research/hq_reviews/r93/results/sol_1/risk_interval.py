"""Точный интервал неизменного начального лота по готовым моментам"""

from fractions import Fraction

from decision import AXIS, CAP, CASES, FEE, GAMMA, MIN_GROSS, RISKY, Law, Signal, lot_at, r58


def mode_interval(signal: Signal, law: Law, count: int) -> dict:
    key = signal.key + "/gamma"
    sid = signal.active[AXIS]
    variance = law.covariance[AXIS][AXIS]
    k = (law.mean[AXIS] - FEE) / variance
    axis_cap = CAP / (1 + FEE * CAP)
    gamma_at_cap = k / axis_cap
    capital_at_cap = 1 - FEE * axis_cap
    gross_at_cap = min(capital_at_cap + row[AXIS] * axis_cap for row in law.rows)
    risky_slack_at_cap = RISKY * capital_at_cap - axis_cap
    residuals = {code: law.mean[i] - FEE - law.covariance[i][AXIS] * k
                 for i, code in enumerate(signal.active) if i != AXIS}
    largest_other = max(residuals, key=residuals.get)
    r58.require(len(law.pivots) == len(signal.active) and all(pivot > 0 for pivot in law.pivots)
                and k > 0 and gross_at_cap >= MIN_GROSS and risky_slack_at_cap > 0
                and residuals[largest_other] <= 0, key,
                "нет доказательства всей задачи от контакта с потолком", "UNKNOWN")
    r58.require(count > 0, key, "в данной пробе нужен положительный первый лот", "UNKNOWN")
    scale = lot_at(signal, sid, k)
    low, high = scale / (count + 1), scale / count
    r58.require(gamma_at_cap < low < GAMMA <= high, key,
                "доказанный отрезок целого не содержит внутренний случай при гамме 3", "UNKNOWN")
    values = dict(mean=law.mean[AXIS], variance=variance, weight_at_three=k / GAMMA,
                  axis_cap=axis_cap, gamma_at_cap=gamma_at_cap, capital_at_cap=capital_at_cap,
                  gross_min_at_cap=gross_at_cap, risky_slack_at_cap=risky_slack_at_cap,
                  smallest_covariance_pivot=min(law.pivots), max_other_residual=residuals[largest_other],
                  lot_scale=scale, lower_open=low, upper_closed=high)
    return dict(status="OK", selected=sid, mark_cents=signal.marks[sid], shares=count,
                max_other_residual_security=largest_other, **{name: str(value) for name, value in values.items()},
                residuals={code: str(value) for code, value in residuals.items()})


def first_interval(signal: Signal, laws: dict[str, Law], count: int) -> dict:
    by_case = {case: mode_interval(signal, laws[case.split("/")[0]], count) for case in CASES}
    low = max(Fraction(row["lower_open"]) for row in by_case.values())
    high = min(Fraction(row["upper_closed"]) for row in by_case.values())
    r58.require(low < GAMMA <= high, signal.key + "/gamma", "нет общей целой ячейки вокруг гаммы 3", "UNKNOWN")
    return dict(status="OK", selected=signal.active[AXIS], shares=count, lower_open=str(low), upper_closed=str(high),
                lower_cases=[case for case, row in by_case.items() if Fraction(row["lower_open"]) == low],
                upper_cases=[case for case, row in by_case.items() if Fraction(row["upper_closed"]) == high],
                by_case=by_case)
