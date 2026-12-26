from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction


from valuation import BOOKS, PAIRS, RATES, SCOPE, Level, pair_status, require


VO_DIGITS = Decimal("0.000000000000001")


@dataclass(frozen=True)
class Drop:
    peak: Level
    trough: Level

    def depth(self, fee):
        p = self.peak.at(fee)
        return Fraction(p - self.trough.at(fee), p)

    @property
    def derivative_numerator(self):
        return self.trough.zero * self.peak.slope - self.trough.slope * self.peak.zero


def max_drawdown(rows):
    peak, trough = rows[0], rows[0]
    best_peak, depth = peak, Fraction(0)
    for row in rows:
        if row[1] > peak[1]:
            peak = row
        current = Fraction(peak[1] - row[1], peak[1])
        if current > depth:
            best_peak, trough, depth = peak, row, current
    return depth, best_peak[0], trough[0]


def realized_returns(rows):
    return [Fraction(second[1] - first[1], first[1]) for first, second in zip(rows, rows[1:])]


def sample_variance(values):
    mean = sum(values) / len(values)
    return sum((x - mean) ** 2 for x in values) / (len(values) - 1)


def variance_update(old_last, mean, delta, n):
    return (2 * delta * (old_last - mean) + delta ** 2 * Fraction(n - 1, n)) / (n - 1)


def volatility(variance):
    with localcontext() as ctx:
        ctx.prec = 60
        ctx.rounding = ROUND_HALF_EVEN
        return (Decimal(variance.numerator) / variance.denominator).sqrt()


def show_vol(x):
    return x.quantize(VO_DIGITS)


def discrete_risk(path, dates, exit_row):
    mark = [(d, path[d]["nav_micro"]) for d in dates]
    end = [*mark[:-1], (dates[-1], exit_row["exit_micro"])]
    old_ret, new_ret = realized_returns(mark), realized_returns(end)
    n = len(old_ret)
    require(n == len(new_ret) == 40 and old_ret[:-1] == new_ret[:-1], "Подмена прежних дневных доходностей")
    old_mean = sum(old_ret) / n
    old_var = sample_variance(old_ret)
    change = variance_update(old_ret[-1], old_mean, new_ret[-1] - old_ret[-1], n)
    new_var = old_var + change
    require(new_var == sample_variance(new_ret), "Не сошлась поправка выборочной дисперсии")
    old_sd, new_sd = volatility(old_var), volatility(new_var)

    old_dd, old_peak, old_low = max_drawdown(mark)
    new_dd, new_peak, new_low = max_drawdown(end)
    prior_dd, prior_peak, prior_low = max_drawdown(mark[:-1])
    before_peak = max(level for _, level in mark[:-1])
    old_last_depth = Fraction(before_peak - mark[-1][1], before_peak)
    final_charge_depth = Fraction(exit_row["cost_micro"], before_peak)
    headroom = max(prior_dd - old_last_depth, Fraction())
    used = min(headroom, final_charge_depth)
    over = final_charge_depth - used
    require(new_dd - old_dd == over, "Порог прежней впадины не сошелся с дополнительной просадкой")
    worst_mark, worst_mark_date = min(zip(old_ret, dates[1:], strict=True))
    worst_exit, worst_exit_date = min(zip(new_ret, dates[1:], strict=True))
    return {
        "model": exit_row["model"], "fee_bp": exit_row["fee_bp"],
        "drawdown_mark": old_dd, "drawdown_exit": new_dd, "drawdown_change": over,
        "peak_mark": old_peak, "trough_mark": old_low, "peak_exit": new_peak, "trough_exit": new_low,
        "last_return_mark": old_ret[-1], "last_return_exit": new_ret[-1],
        "last_return_change": new_ret[-1] - old_ret[-1],
        "worst_session_mark": worst_mark_date, "worst_session_exit": worst_exit_date,
        "worst_return_mark": worst_mark, "worst_return_exit": worst_exit,
        "variance_mark": old_var, "variance_exit": new_var, "variance_change": change,
        "volatility_mark": show_vol(old_sd), "volatility_exit": show_vol(new_sd),
        "volatility_change": show_vol(new_sd - old_sd),
        "prior_drawdown": prior_dd, "prior_peak": prior_peak, "prior_trough": prior_low,
        "mark_last_depth": old_last_depth, "last_cost_depth": final_charge_depth,
        "headroom_to_prior_depth": headroom, "headroom_used": used,
        "mark_excess_over_prior": max(old_last_depth - prior_dd, Fraction()),
        "exit_cost_beyond_prior": over, "valuation": "EXIT_ESTIMATE",
        "status": exit_row["status"], "scope": SCOPE,
    }


def multiply(x, y):
    return x.zero * y.zero, x.zero * y.slope + x.slope * y.zero, x.slope * y.slope


def subtract(x, y):
    return tuple(a - b for a, b in zip(x, y, strict=True))


def polynomial_extrema(coefficients):
    constant, linear, quadratic = coefficients
    high = RATES[-1]
    places = [Fraction(0), Fraction(high)]
    if quadratic:
        vertex = Fraction(-linear, 2 * quadratic)
        if 0 < vertex < high:
            places.append(vertex)
    evaluations = [(constant + linear * p + quadratic * p * p, p) for p in places]
    return min(evaluations), max(evaluations)


def prove_winner(possibilities):
    winner = max(possibilities, key=lambda pair: pair.depth(0))
    weakest = None
    for other in possibilities:
        if other == winner:
            continue
        coefficients = subtract(multiply(other.trough, winner.peak),
                                multiply(winner.trough, other.peak))
        minimum, _ = polynomial_extrema(coefficients)
        require(minimum[0] > 0, f"Нужна новая активная граница между датами {winner} {other}")
        if weakest is None or minimum[0] < weakest[0][0]:
            weakest = minimum, other, coefficients
    require(weakest is not None, "Мало наблюдений для сертификата дат")
    minimum, other, coefficients = weakest
    evidence = {
        "alternatives_checked": len(possibilities) - 1, "min_numerator": minimum[0],
        "fee_bp_at_min_numerator": minimum[1],
        "competitor_start": other.peak.date, "competitor_end": other.trough.date,
        "numerator_c0": coefficients[0], "numerator_c1": coefficients[1], "numerator_c2": coefficients[2],
    }
    return winner, evidence


def order(delta):
    if delta > 0:
        return "LEFT_HIGHER"
    if delta < 0:
        return "RIGHT_HIGHER"
    return "TIE"


def status_at_50(cap):
    return "FIXED" if cap >= RATES[-1] else "PRO_FORMA"


def continuous_gap(pair, kind, left, right, cap):
    lp, rp = left.peak, right.peak
    numerator = subtract(multiply(right.trough, lp), multiply(left.trough, rp))
    denominator = multiply(lp, rp)
    low_guard, _ = polynomial_extrema(tuple(d + 20 * n for d, n in zip(denominator, numerator, strict=True)))
    high_guard, _ = polynomial_extrema(tuple(d - 20 * n for d, n in zip(denominator, numerator, strict=True)))
    a, b = left.derivative_numerator, right.derivative_numerator
    derivative = subtract(tuple(a * n for n in multiply(rp, rp)),
                          tuple(b * n for n in multiply(lp, lp)))
    minimum, maximum = polynomial_extrema(derivative)
    require(minimum[0] > 0 or maximum[0] < 0, f"Нужна внутренняя граница дрейфа разности {(pair, kind)}")
    at_0 = left.depth(0) - right.depth(0)
    at_50 = left.depth(RATES[-1]) - right.depth(RATES[-1])
    require(at_0 * at_50 > 0, f"Нужна граница знака риска {(pair, kind)}")
    return {
        "pair": pair, "fee_bp": 0, "fee_to_bp": RATES[-1], "valuation": kind,
        "gap_at_0": at_0, "gap_at_50": at_50, "gap_min": min(at_0, at_50), "gap_max": max(at_0, at_50),
        "trend": "INCREASING" if minimum[0] > 0 else "DECREASING",
        "derivative_numerator_min": minimum[0], "derivative_numerator_max": maximum[0],
        "lower_5pp_guard_min": low_guard[0], "upper_5pp_guard_min": high_guard[0],
        "within_5pp": "YES" if min(low_guard[0], high_guard[0]) >= 0 else "NO",
        "fixed_until_bp": min(cap, RATES[-1]), "status": "FIXED", "status_at_50": status_at_50(cap),
        "scope": SCOPE,
    }


def risk_tables(paths, dates, series, stocks, exits, caps):
    grid, pair_rows, curves, proof, gaps = [], [], [], [], []
    winners, worst_days = {}, {}
    for book in BOOKS:
        path = series[book]
        end = path[-1]
        exit_path = [*path[:-1], Level(end.date, end.zero, end.slope - stocks[book])]
        for kind, sequence in (("MARK", path), ("EXIT_ESTIMATE", exit_path)):
            require(all(min(row.at(0), row.at(RATES[-1])) > 0 for row in sequence),
                    f"Неположительная стоимость в непрерывном диапазоне {(book, kind)}")
            candidate_pairs = [Drop(p, t) for i, t in enumerate(sequence) for p in sequence[:i + 1]]
            winner, evidence = prove_winner(candidate_pairs)
            worst, daily_evidence = prove_winner([Drop(a, b) for a, b in zip(sequence, sequence[1:])])
            winners[book, kind], worst_days[book, kind] = winner, worst.trough.date
            curves.append({
                "model": book, "fee_bp": 0, "fee_to_bp": RATES[-1], "valuation": kind,
                "peak": winner.peak.date, "trough": winner.trough.date,
                "peak_at_0_micro": winner.peak.zero, "peak_slope_micro_per_bp": winner.peak.slope,
                "trough_at_0_micro": winner.trough.zero, "trough_slope_micro_per_bp": winner.trough.slope,
                "drawdown_at_0": winner.depth(0), "drawdown_at_50": winner.depth(RATES[-1]),
                "worst_session": worst.trough.date, "fixed_until_bp": min(caps[book], RATES[-1]),
                "terminal_defines_drawdown": "YES" if winner.trough.date == dates[-1] else "NO",
                "status": "FIXED", "status_at_50": status_at_50(caps[book]), "scope": SCOPE,
            })
            for metric, active, support in (("MAX_DRAWDOWN", winner, evidence),
                                            ("WORST_SESSION", worst, daily_evidence)):
                proof.append({
                    "model": book, "fee_bp": 0, "fee_to_bp": RATES[-1], "valuation": kind,
                    "metric": metric, "active_start": active.peak.date, "active_end": active.trough.date,
                    **support, "fixed_until_bp": min(caps[book], RATES[-1]),
                    "status": "FIXED", "status_at_50": status_at_50(caps[book]), "scope": SCOPE,
                })

    for exit_row in exits:
        book, fee = exit_row["model"], exit_row["fee_bp"]
        row = discrete_risk(paths[book, fee], dates, exit_row)
        for label, kind in (("mark", "MARK"), ("exit", "EXIT_ESTIMATE")):
            winner = winners[book, kind]
            require((row[f"drawdown_{label}"], row[f"peak_{label}"], row[f"trough_{label}"])
                    == (winner.depth(fee), winner.peak.date, winner.trough.date)
                    and row[f"worst_session_{label}"] == worst_days[book, kind],
                    f"Непрерывный сертификат не совпал с сеткой {(book, fee, kind)}")
        grid.append(row)

    indexed = {(r["model"], r["fee_bp"]): r for r in grid}
    for l, r in PAIRS:
        pair = f"{l}-{r}"
        for fee in RATES:
            left, right = indexed[l, fee], indexed[r, fee]
            dm = left["drawdown_mark"] - right["drawdown_mark"]
            de = left["drawdown_exit"] - right["drawdown_exit"]
            pair_rows.append({
                "pair": pair, "fee_bp": fee, "drawdown_mark_gap": dm, "drawdown_exit_gap": de,
                "drawdown_gap_change": de - dm,
                "drawdown_order_mark": order(dm), "drawdown_order_exit": order(de),
                "volatility_order_mark": order(left["variance_mark"] - right["variance_mark"]),
                "volatility_order_exit": order(left["variance_exit"] - right["variance_exit"]),
                "status": pair_status(left["status"], right["status"]), "scope": SCOPE,
            })
        for kind in ("MARK", "EXIT_ESTIMATE"):
            gaps.append(continuous_gap(pair, kind, winners[l, kind], winners[r, kind], min(caps[l], caps[r])))
    return {
        "risk.csv": grid, "risk_pairs.csv": pair_rows, "risk_curves.csv": curves,
        "risk_proof.csv": proof, "risk_gap_curves.csv": gaps,
    }
