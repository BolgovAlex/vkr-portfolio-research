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
    scope = data["scope"]
    refused = scope["strict_signals"] - scope["strict_ready"]
    means = data["robust_strict_mean_bp"]

    def show(key):
        return f"{means[key]:.6f}".replace(".", ",")

    comparison = ""
    if means["gap"] is not None and means["bound"] is not None:
        comparison = (
            f"Средняя потеря вложения составила {show('gap')} б.п. входящего капитала. "
            f"Средняя верхняя оценка, доступная еще до расчета точного пакета, "
            f"составила {show('bound')} б.п. "
        )
    return f"""### Цена запаса на расходы при задержке выручки

При задержке выручки простой способ соблюсти ограничения состоит в том, чтобы оплачивать покупки с расходами только из прежних свободных денег, а лимиты 10% на бумагу и 80% на все акции рассчитывать после вычета верхней оценки расходов. Запас может вынудить продать часть старых акций даже без покупок. На данных разработки США для цели двух прогнозов (robust) простой резерв оставлял в акциях меньше средств, чем точный максимум, в {main['loss']} из {main['n']} месячных проб по 28 июня 2019 года. В знаменатель включены {refused} общих отказов от состава. {comparison}После уточнения по расходам точного пакета оценка совпала с потерей в {main['tight_refined']} пробах с допуском 10⁻¹⁰ капитала. Каждая проба начиналась с прежнего состояния исторического Келли. Разность вложений не определяет знак разности логарифмического роста и не дает результата самостоятельной стратегии"""
