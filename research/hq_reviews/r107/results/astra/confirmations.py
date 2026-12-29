"""Минимум обязательных полных продаж для неизменных покупок TEST NEXT"""


def _fields(value, expected, path):
    if value is None:
        raise ValueError(f"UNKNOWN {path}")
    if type(value) is not dict:
        raise ValueError(f"STOP {path} type")
    if set(value) - set(expected):
        raise ValueError(f"STOP {path} extra field")
    for field in expected:
        if field not in value:
            raise ValueError(f"UNKNOWN {path}/{field}")


def _integer(value, path, minimum=None):
    if value is None:
        raise ValueError(f"UNKNOWN {path}")
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"STOP {path}")


def _validate(problem):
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
    if any(type(k) is not str or not k.strip() for k in rows):
        raise ValueError("STOP rows/key")
    stock = reserve = 0
    for key in sorted(rows):
        row = rows[key]
        _fields(row, ("old", "mark", "sent", "limit"), key)
        _integer(row["old"], key + "/old", 0)
        _integer(row["mark"], key + "/mark", 1)
        _integer(row["sent"], key + "/sent", -row["old"])
        stock += 10_000 * row["mark"] * row["old"]
        sent, limit = row["sent"], row["limit"]
        if not sent:
            if limit is not None:
                raise ValueError(f"STOP {key}/limit without order")
            continue
        _integer(limit, key + "/limit", 1)
        if sent * (limit - row["mark"]) < 0:
            raise ValueError(f"STOP {key}/limit side")
        if sent > 0:
            reserve += 10_003 * limit * sent

    if problem["opening"] + stock != problem["nav"]:
        raise ValueError("STOP nav balance")
    if reserve > problem["opening"]:
        raise ValueError("STOP opening below reserve")
    return stock


def confirmations(problem):
    """Проверка по лимитам. При невозможности вернуть запасы режима II"""
    stock = _validate(problem)
    nav = problem["nav"]
    initial80 = 8 * nav - 10 * stock
    full_nav = nav
    final_values = {}
    gain = {}
    omit_offset = {}
    for key, row in sorted(problem["rows"].items()):
        unit = 10_000 * row["mark"]
        sent = row["sent"]
        final_values[key] = unit * (row["old"] + sent)
        if not sent:
            continue
        loss = sent * (10_000 * row["limit"] - unit) + 3 * abs(sent) * row["limit"]
        full_nav -= loss
        if sent > 0:
            initial80 -= 8 * loss + 10 * sent * unit
        else:
            # При обязательной продаже растет общий запас и запас самой бумаги
            gain[key] = -10 * sent * unit - 8 * loss
            omit_offset[key] = -10 * sent * unit - loss

    full = {k: full_nav - 10 * amount for k, amount in final_values.items()}
    full80 = initial80 + sum(gain.values())
    issue = min(full, key=lambda k: (full[k], k))
    if full80 < 0 or full[issue] < 0:
        return dict(status="STOP", required=None, s80=full80, s10=full[issue], issue=issue)

    required = {k for k in gain if full[k] - omit_offset[k] < 0}
    s80 = initial80 + sum(gain[k] for k in sorted(required))
    for k in sorted(gain.keys() - required, key=lambda k: (-gain[k], k)):
        if s80 >= 0:
            break
        s80 += gain[k]
        required.add(k)

    # Худший исход для выпуска включает все чужие продажи и отказ от своей, если он разрешен
    for k in sorted(gain.keys() - required):
        full[k] -= omit_offset[k]
    issue = min(full, key=lambda k: (full[k], k))
    if s80 < 0 or full[issue] < 0:
        raise ValueError("UNKNOWN minimum certificate")
    return dict(status="CONDITIONAL" if required else "FREE", required=tuple(sorted(required)),
                s80=s80, s10=full[issue], issue=issue)
