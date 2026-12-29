"""R108. Полный исходный пакет TEST при ограниченном числе подтвержденных продаж"""

from heapq import nsmallest


def _fields(value, names, path):
    if value is None:
        raise ValueError(f"UNKNOWN {path}")
    if type(value) is not dict or set(value).difference(names):
        raise ValueError(f"STOP {path} format")
    for field in names:
        if field not in value:
            raise ValueError(f"UNKNOWN {path}/{field}")


def _integer(value, name, minimum):
    if value is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(value) is not int or value < minimum:
        raise ValueError(f"STOP {name}")


def _validate(problem, k):
    _integer(k, "k", 0)
    _fields(problem, ("nav", "opening", "rows"), "problem")
    _integer(problem["nav"], "nav", 1)
    _integer(problem["opening"], "opening", 0)
    rows = problem["rows"]
    if rows is None:
        raise ValueError("UNKNOWN rows")
    if type(rows) is not dict or not rows:
        raise ValueError("STOP rows")
    if None in rows:
        raise ValueError("UNKNOWN rows/key")
    if any(type(name) is not str or not name.strip() for name in rows):
        raise ValueError("STOP rows/key")

    stock = reserve = 0
    for name, r in rows.items():
        _fields(r, ("old", "mark", "sent", "limit"), name)
        _integer(r["old"], name + "/old", 0)
        _integer(r["mark"], name + "/mark", 1)
        _integer(r["sent"], name + "/sent", -r["old"])
        stock += r["old"] * r["mark"] * 10_000
        qty, limit = r["sent"], r["limit"]
        if qty == 0:
            if limit is not None:
                raise ValueError(f"STOP {name}/limit without order")
            continue
        _integer(limit, name + "/limit", 1)
        if qty * (limit - r["mark"]) < 0:
            raise ValueError(f"STOP {name}/limit side")
        if qty > 0:
            reserve += qty * limit * 10_003
    if stock + problem["opening"] != problem["nav"]:
        raise ValueError("STOP nav balance")
    if reserve > problem["opening"]:
        raise ValueError("STOP reserve exceeds opening")
    return stock


def _stop():
    return dict(status="STOP", required=None, s80=None, s10=None, issue=None)


def certify(problem, k):
    """Минимум строк, затем максимум худшего s80, затем первый кортеж"""
    stock = _validate(problem, k)
    nav_full = problem["nav"]
    slack = 8 * nav_full - 10 * stock
    final = {}
    gain = {}
    own = {}
    for key, r in problem["rows"].items():
        unit = 10_000 * r["mark"]
        qty = r["sent"]
        final[key] = (r["old"] + qty) * unit
        if not qty:
            continue
        loss = qty * (10_000 * r["limit"] - unit) + 3 * abs(qty) * r["limit"]
        nav_full -= loss
        if qty > 0:
            slack -= 10 * qty * unit + 8 * loss
        else:
            gain[key] = -10 * qty * unit - 8 * loss
            own[key] = -10 * qty * unit - loss

    # Полное исполнение остается возможным при любом выборе подтверждений
    full10 = {key: nav_full - 10 * value for key, value in final.items()}
    if min(full10.values()) < 0 or slack + sum(gain.values()) < 0:
        return _stop()

    budget = min(k, len(gain))
    forced = {key for key in gain if full10[key] < own[key]}
    if len(forced) > budget:
        return _stop()
    required = forced.copy()
    slack += sum(gain[key] for key in forced)
    if slack < 0:
        # Достаточно лучших строк в остатке бюджета. Ключ учитывается до отсечения
        best = nsmallest(budget - len(forced), gain.keys() - forced,
                         key=lambda key: (-gain[key], key))
        for key in best:
            required.add(key)
            slack += gain[key]
            if slack >= 0:
                break
        if slack < 0:
            return _stop()

    # Для худшего запаса выпуска проходят все чужие продажи, а его свободная продажа не проходит
    s10, issue = min((value if key in required else value - own.get(key, 0), key)
                     for key, value in full10.items())
    return dict(status="CONDITIONAL" if required else "FREE", required=tuple(sorted(required)),
                s80=slack, s10=s10, issue=issue)
