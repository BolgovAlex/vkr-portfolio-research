"""Единственное решение для каждой активной даты без чтения исходов"""

import json
from math import fsum
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r153 import feed as f
from r132 import feed as archive


def minimum(cov):
    """Перенос между двумя позициями с точным минимумом на отрезке"""
    n = len(cov)
    f.require(
        8 <= n <= 16 and cov.shape == (n, n) and np.isfinite(cov).all(), "Ковариация"
    )
    w = np.full(n, f.TOTAL / n)
    for step in range(20001):
        g = 2 * (cov @ w)
        bound = f.change(w, g) - f.CAP * fsum(sorted(g)[:8])
        if bound <= f.TOL:
            f.require(-1e-12 <= f.gap(cov, w) <= f.TOL, "Граница ошибки")
            return tuple(map(float, w))
        f.require(step < 20000, "Число переносов")
        i = int(np.argmin(np.where(w < f.CAP, g, np.inf)))
        j = int(np.argmax(np.where(w > 0, g, -np.inf)))
        limit = min(f.CAP - w[i], w[j])
        q = cov[i, i] + cov[j, j] - 2 * cov[i, j]
        gain = g[j] - g[i]
        f.require(gain > 0 and limit > 0 and i != j, "Направление")
        a = min(limit, gain / (2 * q)) if q > 0 else limit
        w[i] = f.CAP if a == f.CAP - w[i] else min(f.CAP, w[i] + a)
        w[j] = max(0.0, w[j] - a)
    raise ValueError("Нет решения")


def build(root):
    jobs = archive.records(root, through=f.DAYS[-2])
    rows = []
    for day, end, (job, _, _) in zip(f.DAYS[:-1], f.DAYS[1:], jobs, strict=True):
        f.require((day, end) == (job["day"], job["end"]), "Календарь")
        rows.append(minimum(f.history(job)[1]) if job["ready"] else ())
    f.require(len(rows) == 270 and sum(bool(v) for v in rows) == 205, "Число решений")
    return rows


def main(src, out):
    f.require(not out.exists(), "Нужен новый каталог")
    rows = build(src)
    data = json.dumps(rows, separators=(",", ":"), allow_nan=False) + "\n"
    out.mkdir(mode=0o700)
    with (out / "weights.json").open("x", encoding="ascii") as dst:
        dst.write(data)


if __name__ == "__main__":
    main(*(Path(v) for v in sys.argv[1:]))
