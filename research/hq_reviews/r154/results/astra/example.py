"""Вымышленный пример полного шага с положительной производной"""

import numpy as np
from r154 import feed
from r154.results.astra.api import _evaluate


def sample() -> dict:
    env = feed.envelope((0., 0.) + (.1,) * 6, .31992)
    paths = np.array([(r, -r) + (0.,) * 6 for r in (.201, -.199)])
    return dict(ready=True, **feed.decide(env, {"H": paths, "B": -paths}))


def example() -> dict:
    row = sample()
    own = _evaluate(row, "H")["H"]
    return dict(A=row["A"], budget=row["budget"],
                **{k + "_bp": 1e4 * own[k] for k in ("linear", "penalty", "exact")})
