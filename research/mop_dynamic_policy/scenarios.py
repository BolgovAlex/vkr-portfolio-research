"""Transform a common empirical rank matrix into marginal forecast scenarios."""

import numpy as np


KNOTS = [0.0, 0.05, 0.5, 0.95, 1.0]


def build_scenarios(ranks, quantiles, *, left_scale):
    scenario_columns = []
    for u, (lower, median, upper) in zip(ranks.T, quantiles, strict=True):
        values = [max(-1.0, lower - left_scale * (median - lower) / 6),
                  lower, median, upper, upper + (upper - median) / 6]
        scenario_columns.append(np.interp(u, KNOTS, values))
    return np.column_stack(scenario_columns)
