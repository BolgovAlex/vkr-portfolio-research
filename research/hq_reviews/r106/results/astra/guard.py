"""Точные минимумы запасов для текущего пакета TEST в модели NEXT"""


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


def _validate(problem, mode):
    if mode is None:
        raise ValueError("UNKNOWN mode")
    if type(mode) is not str or mode not in ("I", "II"):
        raise ValueError("STOP mode")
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
        if sent == 0:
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


def guard(problem, mode):
    """Два наименьших запаса и достигающие их исполнения по лимитам"""
    _validate(problem, mode)
    rows = problem["rows"]
    full = {}
    fill80 = {}
    nav_full = nav80 = problem["nav"]
    stock80 = 0
    offsets = {}
    for key in sorted(rows):
        row = rows[key]
        unit = 10_000 * row["mark"]
        sent = row["sent"]
        loss = 0
        if sent:
            full[key] = sent
            loss = sent * (10_000 * row["limit"] - unit) + 3 * abs(sent) * row["limit"]
            nav_full -= loss

        # В I продажа улучшает общий запас и запас своего выпуска
        omit = mode == "I" and sent < 0
        shares = row["old"] if omit else row["old"] + sent
        if sent and not omit:
            fill80[key] = sent
            nav80 -= loss
        stock80 += unit * shares
        # Для минимума по ключу i отменяется только его собственная необязательная продажа
        offsets[key] = (loss if omit else 0) - 10 * unit * shares

    issue = min(offsets, key=lambda k: (offsets[k], k))
    if mode == "I" and full.get(issue, 0) < 0:
        del full[issue]
    return {"s80": 8 * nav80 - 10 * stock80, "s10": nav_full + offsets[issue],
            "issue": issue, "fill80": fill80, "fill10": full}
