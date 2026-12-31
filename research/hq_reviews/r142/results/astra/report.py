"""Счетчики и охраняемые сопоставления по всем годовым окнам"""

from math import fsum


def sign(x):
    return int(x > 0) - int(x < 0)


def support(xs):
    return sum(x != 0 for x in xs)


def allowed(rows, earlier):
    # В том числе разности с двумя парными контрастами R141 и другими парами
    public = list(earlier)
    for row in rows:
        if support(row) < 5:
            return False
        for other in public:
            for scale in (1, -1):
                n = sum(a != scale * b for a, b in zip(row, other, strict=True))
                if 0 < n < 5:
                    return False
        public.append(row)
    return True


def pp(value):
    return round(100 * value, 6)


def publish(scope, cases) -> dict:
    coverage, comparisons = [], []
    prior = [case["terms"][key] for case in cases.values()
             for key in ("direct", "lower", "upper")]
    for pair, case in cases.items():
        terms, counts, values = case["terms"], case["counts"], case["values"]
        diff = tuple(a - b for a, b in zip(terms["mid"], terms["linked"], strict=True))
        coverage.append(dict(pair=pair, **counts,
                             linked_support=support(terms["linked"]),
                             error_support=support(terms["error"])))
        gap_ok = (counts["monthly_support"] >= 5 and support(terms["linked"]) >= 5
                  and allowed([terms["direct"]], prior))
        batch = [terms[k] for k in ("lower", "upper", "mid", "error", "half_width")]
        show = gap_ok and not case["same"] and support(diff) >= 5 and allowed(batch, prior)
        if show:
            prior.extend(batch)
        status = "OK" if show else ("SAME_WEIGHTS" if case["same"] else "SUPPRESSED")
        error = fsum(terms["error"])
        comparisons.append(dict(
            pair=pair, status=status,
            gap_pp=pp(values["gap"]) if gap_ok else None, gap_sign=sign(values["gap"]),
            lower_pp=pp(fsum(terms["lower"])) if show else None,
            upper_pp=pp(fsum(terms["upper"])) if show else None,
            midpoint_pp=pp(values["midpoint"]) if show else None,
            midpoint_sign=sign(values["midpoint"]),
            error_pp=pp(error) if show else None, error_sign=sign(error),
            abs_bound_pp=pp(fsum(terms["half_width"])) if show else None,
        ))
    return dict(scope=scope, status="PASS", future_risk="UNKNOWN",
                coverage=coverage, comparisons=comparisons)


def section(data):
    main = data["comparisons"][0]
    return f"""### Разность средних потерь в худших окнах

Для пары B и H разность ES95 составляет {main['gap_pp']} п.п. Сравнение относится к одной истории разработки"""
