"""Пределы покупки до исполнения и следующего изменения отметок TEST"""

from fractions import Fraction as Q

from r199 import feed


def _failed(point):
    """Каждой строке с дефицитом соответствует свой худший набор цен"""
    failed = [k for k, margin in point["margins"].items() if margin < 0]
    if point["free"] < 0:
        failed.append("CASH")
    if point["nav"] <= 0:
        failed.append("NAV")
    return sorted(failed)


def _radius(full) -> dict:
    """Точная граница исходной очереди из ее состояния при нулевом радиусе"""
    if not full["ok"]:
        return {
            "first_bad_bp": 0,
            "radius_bp": None,
            "radius_reason": "нарушение уже при нулевом радиусе",
            "binding": _failed(full),
        }

    limits = {"DOMAIN": Q(feed.DEN)}
    e = full["equity"]
    if e:
        margins = full["margins"]
        limits["TOTAL"] = Q(margins["TOTAL"], e)
        for k, v in full["values"].items():
            limits[k] = Q(margins[k], e + 8 * v)
    radius = min(limits.values())
    first = radius.numerator // radius.denominator + 1
    result = {
        "first_bad_bp": first if first < feed.DEN else None,
        "radius_bp": feed.ratio(radius),
        "binding": sorted(k for k in limits if limits[k] == radius),
    }
    if first >= feed.DEN:
        result["first_bad_reason"] = "все целые радиусы от 0 до 9999 допустимы"
    return result


def _ceilings(s, r, empty):
    """Точный максимум по одному имени при нулевых остальных покупках"""
    values = empty["values"]
    base = feed.DEN * empty["nav"] - r * empty["equity"]
    factor = 10 * feed.DEN + 8 * r
    weakest = base - factor * max(values.values(), default=0)
    total = empty["margins"]["TOTAL"]
    upper = {}
    for k, (ordered, limit) in sorted(s["buys"].items()):
        mark = s["marks"][k] * feed.CENT
        reserve = limit * (feed.CENT + feed.FEE_BP)
        loss = reserve - mark
        other = feed.DEN * loss + r * mark
        own = other + factor * mark
        aggregate = 4 * feed.DEN * loss + (5 * feed.DEN + r) * mark
        qty = min(
            ordered,
            s["cash"] // reserve,
            total // aggregate,
            weakest // other,
            (base - factor * values.get(k, 0)) // own,
        )
        if qty:
            upper[k] = qty
    return upper


def bounds(s, r) -> dict:
    """Покомпонентные максимумы и проверка их совместной достижимости"""
    try:
        feed.validate(s, r)
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status == "UNKNOWN":
            return {"status": "UNKNOWN", "reason": reason}
        raise ValueError("STOP") from None

    initial = feed.initial(s)
    full = feed.evaluate(s, 0, initial)
    radius = _radius(full)
    first = radius["first_bad_bp"]
    empty = feed.evaluate(s, r, {})
    result = {
        "status": "PASS",
        "feasible": empty["ok"],
        "initial_ok": first is None or r < first,
        **radius,
    }
    if not empty["ok"]:
        return {
            **result,
            "upper": None,
            "upper_turnover": None,
            "attained": False,
            "reason": "нарушение у прежних позиций даже без покупок",
            "failed": _failed(empty),
        }

    upper = _ceilings(s, r, empty)
    joint = feed.evaluate(s, r, upper)
    return {
        **result,
        "upper": upper,
        "upper_turnover": joint["turnover"],
        "attained": joint["ok"],
        "failed": _failed(joint),
    }


def study():
    cases, groups = {}, {}
    for key, s, r in feed.cases():
        row = bounds(s, r)
        feed.require(row["status"] == "PASS", "нет входа", "UNKNOWN")
        cases[key] = row
        groups.setdefault(str(r), []).append(row)
    summary = {
        radius: {
            "cases": len(rows),
            "initial_ok": sum(v["initial_ok"] for v in rows),
            "infeasible": sum(not v["feasible"] for v in rows),
            "attained": sum(v["attained"] for v in rows),
            "incompatible": sum(v["feasible"] and not v["attained"] for v in rows),
        }
        for radius, rows in groups.items()
    }
    return {"cases": cases, "summary": summary}
