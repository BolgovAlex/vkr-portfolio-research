from dataclasses import dataclass
from fractions import Fraction


from ledger import BASE_FEE, BOOKS, PAIRS, RATES, SCOPE, require


@dataclass(frozen=True)
class Level:
    date: str
    zero: int
    slope: int

    def at(self, fee):
        return self.zero + self.slope * fee


@dataclass(frozen=True)
class Drawdown:
    peak: Level
    trough: Level

    def at(self, fee):
        peak = self.peak.at(fee)
        return Fraction(peak - self.trough.at(fee), peak)

    @property
    def derivative_numerator(self):
        return self.trough.zero * self.peak.slope - self.trough.slope * self.peak.zero


def max_drawdown(rows):
    """Равные максимумы датируются первым минимумом, затем первой вершиной"""
    peak = rows[0]
    lowest = (Fraction(0), peak, peak)
    for row in rows:
        if row["nav_micro"] > peak["nav_micro"]:
            peak = row
        depth = Fraction(peak["nav_micro"] - row["nav_micro"], peak["nav_micro"])
        if depth > lowest[0]:
            lowest = depth, peak, row
    return lowest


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


def path_coefficients(base_path):
    return [Level(row["date"], row["nav_micro"] + BASE_FEE * row["cumulative_u"],
                  -row["cumulative_u"]) for row in base_path]


def prove_drawdown(path):
    require(all(min(row.at(0), row.at(RATES[-1])) > 0 for row in path),
            "Неположительная стоимость на тарифном диапазоне")
    possibilities = [Drawdown(peak, trough) for i, trough in enumerate(path) for peak in path[:i + 1]]
    winner = max(possibilities, key=lambda pair: pair.at(0))
    weakest = None
    for other in possibilities:
        if other == winner:
            continue
        coefficients = subtract(multiply(other.trough, winner.peak),
                                multiply(winner.trough, other.peak))
        minimum, _ = polynomial_extrema(coefficients)
        require(minimum[0] > 0, f"Нужна дополнительная граница между датами {winner} {other}")
        if weakest is None or minimum[0] < weakest[0][0]:
            weakest = minimum, other, coefficients
    require(weakest is not None, "Мало наблюдений для проверки просадки")
    minimum, other, coefficients = weakest
    evidence = {
        "other_pairs_checked": len(possibilities) - 1,
        "least_numerator": minimum[0], "fee_bp_at_least_numerator": minimum[1],
        "competitor_peak": other.peak.date, "competitor_trough": other.trough.date,
        "numerator_c0": coefficients[0], "numerator_c1": coefficients[1], "numerator_c2": coefficients[2],
    }
    return winner, evidence


def gap_curve(pair, left, right, cap):
    lp, rp = left.peak, right.peak
    a = left.derivative_numerator
    b = right.derivative_numerator
    numerator = subtract(tuple(a * n for n in multiply(rp, rp)),
                         tuple(b * n for n in multiply(lp, lp)))
    minimum, maximum = polynomial_extrema(numerator)
    require(minimum[0] > 0 or maximum[0] < 0, f"Нужна дополнительная граница разности просадок {pair}")
    first = left.at(0) - right.at(0)
    last = left.at(RATES[-1]) - right.at(RATES[-1])
    require(first * last > 0, f"Нужна граница знака разности просадок {pair}")
    return {
        "pair": pair, "fee_bp": 0, "fee_to_bp": RATES[-1],
        "gap_at_0": first, "gap_at_50": last, "change": last - first,
        "trend": "INCREASING" if minimum[0] > 0 else "DECREASING",
        "derivative_numerator_c0": numerator[0], "derivative_numerator_c1": numerator[1],
        "derivative_numerator_c2": numerator[2],
        "derivative_numerator_min": minimum[0], "derivative_numerator_max": maximum[0],
        "fixed_until_bp": min(RATES[-1], cap), "status_at_50": "FIXED" if cap >= RATES[-1] else "PRO_FORMA",
        "scope": SCOPE,
    }


def assess_risk(daily, base_paths, caps):
    grouped = {(book, fee): [] for book in BOOKS for fee in RATES}
    for row in daily:
        grouped[row["model"], row["fee_bp"]].append(row)
    winners, grid, curves, proof = {}, [], [], []
    for book in BOOKS:
        winner, evidence = prove_drawdown(path_coefficients(base_paths[book]))
        winners[book] = winner
        threshold = caps[book].threshold
        curves.append({
            "model": book, "fee_bp": 0, "fee_to_bp": RATES[-1],
            "peak": winner.peak.date, "trough": winner.trough.date,
            "peak_at_0_micro": winner.peak.zero, "peak_slope_micro_per_bp": winner.peak.slope,
            "trough_at_0_micro": winner.trough.zero, "trough_slope_micro_per_bp": winner.trough.slope,
            "depth_at_0": winner.at(0), "depth_at_50": winner.at(RATES[-1]),
            "depth_change": winner.at(RATES[-1]) - winner.at(0),
            "derivative_numerator": winner.derivative_numerator,
            "fixed_until_bp": min(RATES[-1], threshold),
            "status_at_50": "FIXED" if threshold >= RATES[-1] else "PRO_FORMA", "scope": SCOPE,
        })
        proof.append({
            "model": book, "fee_bp": 0, "fee_to_bp": RATES[-1],
            "peak": winner.peak.date, "trough": winner.trough.date, **evidence, "scope": SCOPE,
        })
        for fee in RATES:
            rows = grouped[book, fee]
            depth, peak, trough = max_drawdown(rows)
            require((depth, peak["date"], trough["date"])
                    == (winner.at(fee), winner.peak.date, winner.trough.date),
                    f"Дневная и непрерывная просадки разошлись {(book, fee)}")
            terminal_only = [*base_paths[book][:-1], rows[-1]]
            shortcut, _, _ = max_drawdown(terminal_only)
            grid.append({
                "model": book, "fee_bp": fee, "peak": peak["date"], "trough": trough["date"],
                "peak_nav_micro": peak["nav_micro"], "trough_nav_micro": trough["nav_micro"],
                "depth": depth, "terminal_only_depth": shortcut,
                "terminal_only_error": shortcut - depth, "status": rows[-1]["status"], "scope": SCOPE,
            })

    gap_rows, gap_curves = [], []
    for left, right in PAIRS:
        pair = f"{left}-{right}"
        cap = min(caps[left].threshold, caps[right].threshold)
        gap_curves.append(gap_curve(pair, winners[left], winners[right], cap))
        for fee in RATES:
            gap_rows.append({
                "pair": pair, "fee_bp": fee, "depth_gap": winners[left].at(fee) - winners[right].at(fee),
                "status": "FIXED" if fee <= cap else "PRO_FORMA", "scope": SCOPE,
            })
    return {
        "drawdown.csv": grid, "drawdown_curve.csv": curves, "drawdown_proof.csv": proof,
        "drawdown_gaps.csv": gap_rows, "drawdown_gap_curves.csv": gap_curves,
    }
