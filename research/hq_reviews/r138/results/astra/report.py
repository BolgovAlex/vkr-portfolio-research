"""В открытый результат попадают только счетчики и защищенные средние"""

from itertools import product
from math import fsum

from r138.feed import RULES, STRICT_END, TOL


def safe(values):
    # После пропуска нулей исключаем и почти постоянный ряд
    active = sorted(x for x in values if abs(x) > TOL)
    if len(active) < 5:
        return False
    width = len(active) - 5
    return all(active[i + width] - active[i] > 2 * TOL for i in range(5))


def means_bp(points):
    # Только основная цель и одно окно, без вложенных групп
    released = []
    means = {}
    for key in ("gap", "bound", "refined"):
        series = [p[key] for p in points]
        # Проверяем также суммы и разности с уже выводимыми оценками
        ok = all(
            safe(fsum((value, *(k * xs[i] for k, xs in zip(signs, released))))
                 for i, value in enumerate(series))
            for signs in product((-1, 0, 1), repeat=len(released))
        )
        means[key] = round(10000 * fsum(series) / len(series), 6) if ok else None
        if ok:
            released.append(series)
    return means


def counts(window, name, points):
    n = len(points)
    row = dict(window=window, target=name, n=n,
               loss=sum(p["gap"] > TOL for p in points),
               equal=sum(abs(p["gap"]) <= TOL for p in points),
               zero_bound=sum(p["bound"] <= TOL for p in points),
               tight_bound=sum(p["bound"] - p["gap"] <= TOL for p in points),
               tight_refined=sum(p["refined"] - p["gap"] <= TOL for p in points),
               improved=sum(p["bound"] - p["refined"] > TOL for p in points))
    if window == "strict":
        for key in ("gap", "bound", "refined"):
            for bp in (1, 5):
                row[f"{key}_over_{bp}bp"] = sum(p[key] > bp / 10000 + TOL for p in points)
    return row


def publish(scope, groups):
    return dict(
        scope=scope,
        strict_end=str(STRICT_END),
        status="PASS",
        growth_sign_from_investment="UNKNOWN",
        comparison="retain.F - simple.F",
        tolerance=TOL,
        robust_strict_mean_bp=means_bp([point["robust"] for point in groups["strict"]]),
        comparisons=[counts(window, name, [point[name] for point in batch])
                     for window, batch in groups.items() for name in RULES],
    )


def section(data):
    main = next(r for r in data["comparisons"]
                if r["window"] == "strict" and r["target"] == "robust")
    return f"""### Цена запаса на расходы при задержке выручки

В {main['loss']} из {main['n']} основных месячных проб по цели robust простой резерв оставлял в акциях меньше капитала, чем точное решение. Из границы объема вложения знак логарифмического роста не следует"""
