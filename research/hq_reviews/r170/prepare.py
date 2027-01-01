"""Единственное получение численных предложений. Для повтора с описью решатель не нужен"""

from hashlib import sha256
import json
from pathlib import Path
import sys
import warnings

import numpy as np
from scipy.optimize import linprog, OptimizeWarning

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r170 import feed
from r170.feed import q, require, ONE, ZERO, LAWS


def complete(values, caps, total):
    """Точное восстановление суммы в ограниченном параллелепипеде"""
    result = [max(ZERO, min(q(x), cap)) for x, cap in zip(values, caps, strict=True)]
    diff = total - sum(result, ZERO)
    for i, c in enumerate(caps):
        change = min(c - result[i], diff) if diff >= 0 else max(-result[i], diff)
        result[i] += change
        diff -= change
    require(diff == 0, "Нет места для остатка")
    return result


def offer(book, paths):
    n = len(paths["H"])
    m = len(book["d"])
    mat = np.array([r for law in LAWS for r in paths[law]], dtype=float)
    width = m + 2 * n + 2
    limits = np.zeros((2 * n + 2, width))
    limits[: 2 * n, :m] = -mat
    limits[: 2 * n, m] = -1
    limits[: 2 * n, m + 1 : -1] = -np.eye(2 * n)
    limits[-2:, m] = 1
    limits[-2:, -1] = -1
    limits[-2, m + 1 : m + 1 + n] = 20 / n
    limits[-1, m + 1 + n : -1] = 20 / n
    rhs = np.r_[mat @ np.asarray(book["h"], dtype=float), 0.0, 0.0]
    budget = np.zeros((1, width))
    budget[0, :m] = 1
    obj = np.zeros(width)
    obj[-1] = 1
    bounds = (
        [(0, float(v)) for v in book["d"]]
        + [(None, None)]
        + [(0, None)] * (2 * n)
        + [(None, None)]
    )
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore", message="Unrecognized options.*", category=OptimizeWarning
        )
        res = linprog(
            obj,
            A_ub=limits,
            b_ub=rhs,
            A_eq=budget,
            b_eq=[float(book["U"])],
            bounds=bounds,
            method="highs-ds",
            options={
                "threads": 1,
                "primal_feasibility_tolerance": 1e-9,
                "dual_feasibility_tolerance": 1e-9,
            },
        )
    if not res.success:
        return None
    p = complete(res.x[:m], book["d"], book["U"])
    dual = -res.ineqlin.marginals
    theta = complete(dual[-2:], (ONE, ONE), ONE)
    w = complete(dual[: 2 * n], [20 * v / n for v in theta for _ in range(n)], ONE)
    return dict(
        p=list(map(str, p)),
        theta=list(map(str, theta)),
        w=[list(map(str, g)) for g in (w[:n], w[n:])],
    )


def main(root, file):
    require(not file.exists(), "Нужен новый выход")
    offers = []

    def propose(book, paths):
        require(len(offers) < 615, "Бюджет")
        offers.append(offer(book, paths))
        return offers[-1]

    ready = sum(int(r["ready"]) for r in feed.walk(root, propose))
    require(ready == 205, "Число активных сигналов")
    data = (json.dumps(offers, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with file.open("xb") as f:
        f.write(data)
    print(sha256(data).hexdigest() + "  solutions.json")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception:
        raise SystemExit("STOP - подготовка предложений не завершена") from None
