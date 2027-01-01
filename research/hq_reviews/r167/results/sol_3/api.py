"""Пороги оплаты на фиксированных половинах R167"""

from fractions import Fraction as Q

from r167 import feed


def required(purchases, sales, cash):
    """Точная нижняя граница зачета. None означает дефицит без выручки"""
    excess = (1 + feed.F) * purchases - cash - feed.EPS
    if excess <= 0:
        return feed.ZERO
    proceeds = (1 - feed.F) * sales
    return excess / proceeds if proceeds else None


def _joint(a, b):
    return None if a is None or b is None else max(a, b)


def _covered(threshold, rho):
    return threshold is not None and threshold <= rho


def _lowers(before, after):
    return after is not None and (before is None or after < before)


def signal_thresholds(a, b, pair):
    """Точные величины одного сигнала остаются в памяти"""
    separate = _joint(
        required(a["P"], a["S"], a["C"]), required(b["P"], b["S"], b["C"])
    )
    P, S, C = pair["P"], pair["S"], pair["C"]
    return dict(
        SEPARATE=separate,
        POOL=required(pair["gross_p"], pair["gross_s"], C),
        LOCK=required(P, S, C),
        NET=required(P, S, C + pair["K"]),
    )


def settlement(rows):
    """Публичные счетчики, ступени и признаки без раскрытия точных порогов"""
    result = {
        name: dict(
            n=0,
            crossed=0,
            grid={str(pct): dict(pool_ok=0, net_ok=0) for pct in feed.GRID},
        )
        for name in feed.PAIRS
    }
    joint = {name: dict.fromkeys(feed.MODES, feed.ZERO) for name in feed.PAIRS}
    grid = tuple((pct, Q(pct, 100)) for pct in feed.GRID)
    for row in rows:
        for name in feed.PAIRS:
            a, b = (row["books"][book] for book in name)
            pair = row["pairs"][name]
            thresholds = signal_thresholds(a, b, pair)
            group, limits = result[name], joint[name]
            group["n"] += 1
            group["crossed"] += pair["X"] > feed.EPS
            for mode, threshold in thresholds.items():
                limits[mode] = _joint(limits[mode], threshold)

            for pct, rho in grid:
                covered = {mode: _covered(t, rho) for mode, t in thresholds.items()}
                gaps = feed.gaps(a, b, pair, rho)
                feed.require(
                    all(covered[mode] == (gaps[mode] <= feed.EPS) for mode in feed.MODES),
                    "STOP_THRESHOLD_GRID",
                )
                step = group["grid"][str(pct)]
                step["pool_ok"] += covered["POOL"]
                step["net_ok"] += covered["NET"]

    for name, group in result.items():
        limits = joint[name]
        group["first_grid"] = {
            mode: next(
                (pct for pct, rho in grid if group["n"] and _covered(limits[mode], rho)),
                None,
            )
            for mode in feed.MODES
        }
        group["lowers_now"] = _lowers(limits["POOL"], limits["LOCK"])
        group["lowers_past"] = _lowers(limits["LOCK"], limits["NET"])
    return result
