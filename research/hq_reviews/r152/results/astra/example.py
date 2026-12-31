"""Двухточечные вымышленные распределения при одинаковом среднем"""

from math import fsum, log, log1p


def example():
    mu = 0.016
    fee = 0.001
    threshold = log1p(0.4 * fee) - log1p(0.8 * fee) + mu / 2

    def mean_loss(amplitude, factor):
        y = (factor * (mu - amplitude), factor * (mu + amplitude))
        return fsum(x - log1p(x) for x in y) / 2

    truth = mean_loss(0.20, 1)
    gap = truth - mean_loss(0.20, 0.5)
    result = []
    for label, amplitude in (("Закон исхода", 0.20), ("H", 0.36), ("B", 0.14)):
        e, half = mean_loss(amplitude, 1), mean_loss(amplitude, 0.5)
        score = log(e) + truth / e
        result.append(dict(law=label, v_e_bp=e * 1e4, v_half_bp=half * 1e4,
                           gap_bp=(e - half) * 1e4, threshold_bp=threshold * 1e4,
                           expected_s=score, gap_error_bp=(e - half - gap) * 1e4,
                           criterion_bp=(threshold - (e - half)) * 1e4,
                           chosen="E" if threshold - (e - half) > 1e-10 else "HALF"))
    return result
