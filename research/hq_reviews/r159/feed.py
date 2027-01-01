"""Сопоставление долей на прежних отрезках при общем обороте за весь календарь"""

from math import fsum, isfinite, log
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from r158 import feed as prior
from r158.feed import (
    DAYS,
    DELTA,
    EPS,
    RATE,
    require,
    package,
    funding,
    execution,
    interval,
)
from r143.results.sol_1.api import block_indices

RULES = ("joint", "fixed", "past")
BLOCKS = (6, 3, 12)


def share(mass, spent):
    """Половина при пустой истории, иначе доля из необязательного оборота"""
    require(isfinite(mass) and isfinite(spent) and 0 <= spent <= mass, "Бюджет")
    return spent / mass if mass > 0 else 0.5


def planned(signals):
    # Доля past рассчитывается до включения текущей покупки в историю
    available = []
    used = []
    rows = []
    for s in signals:
        lag = share(fsum(available), fsum(used))
        d = 2 * min(s["P"], s["N"])
        weight = d if d > EPS else 0.0
        alpha = s["lambdas"]["joint"]
        rows.append(dict(s, d=weight, alpha=alpha, past=lag if weight else alpha))
        available.append(weight)
        used.append(weight * alpha)
    fixed = share(fsum(available), fsum(used))
    result = []
    difference = []
    for s in rows:
        const = fixed if s["d"] else s["alpha"]
        fractions = dict(joint=s["alpha"], past=s["past"], fixed=const)
        weights = {
            name: prior.line.blend(s["y"], s["z"], lam)
            for name, lam in fractions.items()
        }
        row = dict(s, lambdas=fractions, weights=weights)
        turnover = {name: package(row, name)[1] for name in RULES}
        require(
            all(
                abs(turnover[name] - turnover["joint"] - (lam - s["alpha"]) * s["d"])
                <= EPS
                for name, lam in fractions.items()
            ),
            "Линейность",
        )
        difference.append(turnover["joint"] - turnover["fixed"])
        result.append(dict(row, turn=turnover))
    require(abs(fsum(difference)) <= EPS, "Суммарный оборот")
    return tuple(result)


def mark(row, actual):
    """Капитал для двух концов, без интерполяции логарифмов"""

    def wealth(w):
        turn = prior.line.turnover(row["c"], row["e"], w)
        plan = (w, turn, RATE * turn)
        m = prior.mark(plan, actual)["multiplier"]
        require(m is not None and isfinite(m) and m > 0, "UNKNOWN исход")
        return m

    if row["d"] > 0:
        a, b = wealth(row["y"]), wealth(row["z"])
    else:
        a = b = wealth(row["weights"]["joint"])
    net = {}
    for name in RULES:
        lam = row["lambdas"][name]
        g = a + lam * (b - a)
        require(g > 0 and abs(wealth(row["weights"][name]) - g) <= EPS, "Множитель")
        net[name] = log(g)
    return dict(row, a=a, b=b, net=net)


def panel(root, *, with_close=False):
    rows = planned(prior.walk(root))
    require(
        len(rows) == 270
        and sum(r["ready"] for r in rows) == 205
        and sum(r["d"] > 0 for r in rows) == 131,
        "Охват",
    )
    if not with_close:
        return rows
    events = prior.line.prior.events(Path(root), with_close=True, through=DAYS[-2])
    marked = []
    for row in rows:
        tag, signal = next(events)
        close, finish = next(events)
        require(
            tag == "signal"
            and close == "close"
            and signal["job"]["day"] == row["day"] == finish["day"]
            and finish["end"] == row["end"],
            "Даты",
        )
        marked.append(mark(row, tuple(finish["actual"])))
    require(next(events, None) is None, "Календарь")
    return tuple(marked)


def resample_fixed(rows, block):
    """Разность средних логарифмов, общая доля заново при каждой круговой выборке"""
    require(block in BLOCKS and len(rows) == 270, "Блок")
    indices = block_indices(len(rows), block)
    d, spent, a, change, original = (
        np.array(v, dtype=float)
        for v in zip(
            *(
                (
                    r["d"],
                    r["d"] * r["alpha"],
                    r["a"],
                    r["b"] - r["a"],
                    r["net"]["joint"],
                )
                for r in rows
            ),
            strict=True,
        )
    )
    mass = d[indices].sum(axis=1)
    fixed = np.divide(
        spent[indices].sum(axis=1), mass, out=np.full_like(mass, 0.5), where=mass > 0
    )
    require(np.all((fixed >= 0) & (fixed <= 1)), "Бюджет повторов")
    effects = original[indices] - np.log(a[indices] + fixed[:, None] * change[indices])
    means = effects.mean(axis=1)
    order = np.argsort(means, kind="stable")
    low, high = np.quantile(means, (0.025, 0.975), method="linear")
    point = [r["net"]["joint"] - r["net"]["fixed"] for r in rows]
    support = [sum(abs(x) > EPS for x in point)]
    for p in (0.025, 0.975):
        i = int((len(order) - 1) * p)
        support.append(
            min(
                len(np.unique(indices[j][abs(effects[j]) > EPS]))
                for j in order[i : i + 2]
            )
        )
    return dict(
        n=len(rows),
        mean=fsum(point) / len(rows),
        low=float(low),
        high=float(high),
        support=tuple(support),
    )
