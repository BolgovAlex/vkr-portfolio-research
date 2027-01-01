"""Границы целых продаж R196 для независимой переоценки остатков TEST"""

from r196 import feed


def _envelope(available, budget, own, cross, total):
    """Верхняя граница остатка по каждой бумаге при лучших соседях"""
    keep = available.copy()
    while True:
        credit = {k: max(0, -cross[k]) * n for k, n in keep.items()}
        best = budget + sum(credit.values())
        nxt = {
            k: min(n, (best - credit[k]) // own[k], 4 * budget // total[k])
            for k, n in keep.items()
        }
        if nxt == keep:
            return keep
        keep = nxt


def _witness(keep, budget, own, cross, total):
    """Ограничиваем общую позицию, затем устраняем нарушения по именам"""
    left = keep.copy()
    room = 4 * budget
    for k in left:
        left[k] = min(left[k], room // total[k])
        room -= total[k] * left[k]
    while True:
        common = budget - sum(cross[k] * n for k, n in left.items())
        nxt = {
            k: min(n, (common + cross[k] * n) // own[k])
            for k, n in left.items()
        }
        if nxt == left:
            return left
        left = nxt


def _sales(old, keep):
    return {k: old[k] - n for k, n in keep.items() if old[k] > n}


def _certificate(keep, left, budget, cross, direct, r, gap):
    """В пределах оборота свидетеля даже лучшая общая поправка мала"""
    common = budget - sum(cross[k] * n for k, n in keep.items())
    return all(
        (left[k] + 1) * direct[k] > common + r * gap
        for k in keep if left[k] < keep[k]
    )


def bounds(s, rule, r, deposit=0):
    """Ограничиваем снизу каждую продажу, сверху только минимальный оборот"""
    try:
        feed.validate(s, rule, r, deposit)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": reason}
        raise ValueError("STOP") from None

    old = s["old"]
    forced = feed.required(s, rule)
    available = {k: old[k] - forced.get(k, 0) for k in sorted(old)}
    value = {k: s["marks"][k] * feed.CENT for k in available}
    loss = {k: feed.cost(s["marks"][k], feed.BAND) for k in available}
    # Общая опорная точка для аффинных запасов - продажа всего остатка
    budget = feed.DEN * (s["nav"] + deposit - sum(old[k] * loss[k] for k in old))
    cross = {k: r * v - feed.DEN * loss[k] for k, v in value.items()}
    direct = {k: (10 * feed.DEN + 8 * r) * v for k, v in value.items()}
    own = {k: direct[k] + cross[k] for k in value}
    total = {
        k: (5 * feed.DEN + r) * v - 4 * feed.DEN * loss[k]
        for k, v in value.items()
    }

    keep = _envelope(available, budget, own, cross, total)
    left = _witness(keep, budget, own, cross, total)
    lower, upper = _sales(old, keep), _sales(old, left)
    lo = feed.objective(s, lower)[0]
    plan = feed.evaluate(s, rule, r, upper, deposit)
    hi = feed.objective(s, upper)[0]
    feed.require(plan["ok"] and lo <= hi == plan["turnover"], "свидетель")
    # Если соседи только помогают продажей, каждое ограничение достигается отдельно
    least = "YES" if lo == hi else "UNKNOWN"
    if lo < hi and all(cross[k] >= 0 for k in keep if keep[k]):
        least = "NO"
    return {
        "status": "PASS",
        "lower": lower,
        "upper": upper,
        "lower_turnover": lo,
        "upper_turnover": hi,
        "least": least,
        "certified": _certificate(keep, left, budget, cross, direct, r, hi - lo),
    }


def _summary(rows):
    gaps = [v["upper_turnover"] - v["lower_turnover"] for v in rows]
    return {
        "cases": len(rows),
        "base_ok": sum(v["base_ok"] for v in rows),
        "coincide": gaps.count(0),
        "no_least": sum(v["least"] == "NO" for v in rows),
        "certified": sum(v["certified"] for v in rows),
        "max_gap": max(gaps),
    }


def study():
    cases, groups = {}, {}
    for key, s, rule, r, base in feed.cases():
        result = bounds(s, rule, r)
        feed.require(result["status"] == "PASS", "нет входа", "UNKNOWN")
        row = {**result, "base_ok": feed.evaluate(s, rule, r, base)["ok"]}
        cases[key] = row
        groups.setdefault(f"{rule}/{r}", []).append(row)
    return {
        "cases": cases,
        "summary": {
            **_summary(list(cases.values())),
            "by_rule_radius": {key: _summary(rows) for key, rows in groups.items()},
        },
    }
