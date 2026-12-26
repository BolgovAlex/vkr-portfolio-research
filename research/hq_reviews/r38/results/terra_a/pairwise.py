"""Точные условные границы для пары альтернативных книг R38.

Суммы и цены выражены в центах, денежные результаты - в Fraction. Функция
не оценивает действительную глубину и не моделирует совершение сделок.
"""

from fractions import Fraction


NET = Fraction(9997, 10000)
LOSS_LIMIT = Fraction(10, 10000)

# Оценка суммарной длины сохраненных битсетов и запаса на их обработку.
# При превышении расчет прекращается с UNKNOWN, а не с NO_FEASIBLE.
MAX_REACHABILITY_BITS = 1_200_000_000


def _positive_int(value, name):
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} должен быть положительным целым")
    return value


def _normalize_book(book):
    if not isinstance(book, dict):
        raise ValueError("книга должна быть словарем")
    model = book.get("model")
    if not isinstance(model, str) or not model:
        raise ValueError("model должен быть непустой строкой")
    nav = book.get("nav_cents")
    if type(nav) is int:
        nav = Fraction(nav)
    elif not isinstance(nav, Fraction):
        raise ValueError("nav_cents должен быть точным числом Fraction или int")
    positions = book.get("positions")
    if not isinstance(positions, (list, tuple)):
        raise ValueError("positions должен быть списком позиций")

    by_id = {}
    for position in positions:
        if not isinstance(position, dict):
            raise ValueError("позиция должна быть словарем")
        security_id = position.get("security_id")
        if not isinstance(security_id, str) or not security_id:
            raise ValueError("security_id должен быть непустой строкой")
        if security_id in by_id:
            raise ValueError(f"повтор позиции {security_id}")
        item = {key: _positive_int(position.get(key), key) for key in ("Q", "S", "L", "P")}
        if item["P"] < item["L"]:
            raise ValueError(f"P < L для {security_id}")
        by_id[security_id] = item
    return {"model": model, "nav_cents": nav, "positions": by_id}


def _bounds_plan(positions, base):
    """Двоичное разложение оставшихся количеств и оценка памяти битсета."""
    chunks = []
    prefix = 0
    stored_bits = 0
    for security_id, position in positions.items():
        weight = position["P"] - position["L"]
        remaining = position["Q"] - base[security_id]
        size = 1
        while weight and remaining:
            count = min(size, remaining)
            # Сохраняется состояние до добавления очередного блока.
            stored_bits += prefix + 1
            chunks.append((security_id, count, weight))
            prefix += count * weight
            remaining -= count
            size *= 2
    return chunks, prefix, stored_bits


def _reachable(chunks):
    bits = 1
    history = []
    for security_id, count, weight in chunks:
        history.append((security_id, count, weight, bits))
        bits |= bits << (count * weight)
    return bits, history


def _restore(target, history, base):
    k = dict(base)
    for security_id, count, weight, before in reversed(history):
        if (before >> target) & 1:
            continue
        target -= count * weight
        if target < 0 or not ((before >> target) & 1):
            raise AssertionError("не удалось восстановить достижимую сумму")
        k[security_id] += count
    if target != 0:
        raise AssertionError("неполное восстановление суммы")
    return k


def _base_loss(book, base):
    marked = sum(p["Q"] * p["S"] for p in book["positions"].values())
    gross = sum(
        p["Q"] * p["L"] + base[sid] * (p["P"] - p["L"])
        for sid, p in book["positions"].items()
    )
    return marked, Fraction(marked) - NET * gross


def _filter_cap(bits, base_loss, marked, max_gain):
    required = (base_loss - LOSS_LIMIT * marked) / NET
    threshold = -((-required.numerator) // required.denominator)
    if threshold <= 0:
        return bits
    if threshold > max_gain:
        return 0
    return (bits >> threshold) << threshold


def _extremes(bits):
    return (bits & -bits).bit_length() - 1, bits.bit_length() - 1


def _witness(a, b, mode, ids, k_a, k_b):
    per_security = {}
    loss_a = Fraction(0)
    loss_b = Fraction(0)
    depth = {}
    for sid in ids:
        pa = a["positions"].get(sid)
        pb = b["positions"].get(sid)
        price = pa if pa is not None else pb
        qa = pa["Q"] if pa else 0
        qb = pb["Q"] if pb else 0
        ka = k_a.get(sid, 0)
        kb = k_b.get(sid, 0)
        if mode == "COMMON":
            depth[sid] = max(ka, kb)
            if ka != min(depth[sid], qa) or kb != min(depth[sid], qb):
                raise AssertionError("некорректная общая глубина")
        gross_a = ka * price["P"] + (qa - ka) * price["L"]
        gross_b = kb * price["P"] + (qb - kb) * price["L"]
        item_loss_a = Fraction(qa * price["S"]) - NET * gross_a
        item_loss_b = Fraction(qb * price["S"]) - NET * gross_b
        loss_a += item_loss_a
        loss_b += item_loss_b
        per_security[sid] = {
            "Q_a": qa, "Q_b": qb, "S": price["S"], "L": price["L"], "P": price["P"],
            "k_a": ka, "k_b": kb,
            "gross_a_cents": Fraction(gross_a), "gross_b_cents": Fraction(gross_b),
            "net_a_cents": NET * gross_a, "net_b_cents": NET * gross_b,
            "loss_a_cents": item_loss_a, "loss_b_cents": item_loss_b,
            "delta_adjustment_cents": item_loss_b - item_loss_a,
        }
    witness = {
        "mode": mode,
        "k_a": {sid: k_a.get(sid, 0) for sid in ids},
        "k_b": {sid: k_b.get(sid, 0) for sid in ids},
        "loss_a_cents": loss_a,
        "loss_b_cents": loss_b,
        "delta_cents": a["nav_cents"] - loss_a - b["nav_cents"] + loss_b,
        "per_security": per_security,
    }
    if mode == "COMMON":
        witness["depth"] = depth
    else:
        witness["depth_a"] = dict(witness["k_a"])
        witness["depth_b"] = dict(witness["k_b"])
    return witness


def _empty_result(a, b, mode, cap):
    delta = a["nav_cents"] - b["nav_cents"]
    return {
        "status": None,
        "reason": None,
        "mode": mode,
        "cap": cap,
        "model_a": a["model"],
        "model_b": b["model"],
        "initial_nav_delta_cents": delta,
        "initial_order": "A>B" if delta > 0 else "A<B" if delta < 0 else "A=B",
        "loss_limit_a_cents": None,
        "loss_limit_b_cents": None,
        "relative_loss_a_status": None,
        "relative_loss_b_status": None,
        "min_delta_cents": None,
        "max_delta_cents": None,
        "min_witness": None,
        "max_witness": None,
        "strict_sign_change": None,
        "zero_status": "NOT_DEFINED",
        "zero_witness": None,
        "zero_proof": None,
        "execution_status": "UNKNOWN",
        "depth_status": "UNKNOWN",
    }


def _analyze(a, b, mode, cap, result):
    ids = sorted(a["positions"].keys() | b["positions"].keys())
    for sid in a["positions"].keys() & b["positions"].keys():
        if any(a["positions"][sid][key] != b["positions"][sid][key] for key in ("S", "L", "P")):
            raise ValueError(f"несовпадающие цены для {sid}")

    # При общей глубине подъем d до min(Qa,Qb) добавляет обеим книгам
    # одинаковую выручку, сохраняя их разность и улучшая каждый лимит.
    # Дальше приросты для двух книг принадлежат разным выпускам.
    base_a = {}
    base_b = {}
    for sid in ids:
        qa = a["positions"].get(sid, {}).get("Q", 0)
        qb = b["positions"].get(sid, {}).get("Q", 0)
        common = min(qa, qb) if mode == "COMMON" else 0
        if qa:
            base_a[sid] = common
        if qb:
            base_b[sid] = common

    mark_a, base_loss_a = _base_loss(a, base_a)
    mark_b, base_loss_b = _base_loss(b, base_b)
    result["loss_limit_a_cents"] = LOSS_LIMIT * mark_a
    result["loss_limit_b_cents"] = LOSS_LIMIT * mark_b
    result["relative_loss_a_status"] = "DEFINED" if mark_a else "UNDEFINED"
    result["relative_loss_b_status"] = "DEFINED" if mark_b else "UNDEFINED"
    base_delta = a["nav_cents"] - base_loss_a - b["nav_cents"] + base_loss_b

    chunks_a, max_gain_a, stored_a = _bounds_plan(a["positions"], base_a)
    chunks_b, max_gain_b, stored_b = _bounds_plan(b["positions"], base_b)
    # Запас на итоговые битсеты, сдвиги, фильтры, пересечение и реконструкцию.
    planned_bits = stored_a + stored_b + 8 * (max_gain_a + max_gain_b + 2)
    result["estimated_reachability_bits"] = planned_bits
    result["reachability_bit_budget"] = MAX_REACHABILITY_BITS
    if planned_bits > MAX_REACHABILITY_BITS:
        result.update(status="UNKNOWN", reason="RESOURCE_LIMIT")
        return result

    bits_a, history_a = _reachable(chunks_a)
    bits_b, history_b = _reachable(chunks_b)
    if cap:
        bits_a = _filter_cap(bits_a, base_loss_a, mark_a, max_gain_a)
        bits_b = _filter_cap(bits_b, base_loss_b, mark_b, max_gain_b)
    if not bits_a or not bits_b:
        result.update(status="NO_FEASIBLE", reason="LOSS_LIMIT")
        return result

    min_a, max_a = _extremes(bits_a)
    min_b, max_b = _extremes(bits_b)

    def witness(gain_a, gain_b):
        return _witness(a, b, mode, ids, _restore(gain_a, history_a, base_a), _restore(gain_b, history_b, base_b))

    min_delta = base_delta + NET * (min_a - max_b)
    max_delta = base_delta + NET * (max_a - min_b)
    result.update(
        status="OK",
        min_delta_cents=min_delta,
        max_delta_cents=max_delta,
        min_witness=witness(min_a, max_b),
        max_witness=witness(max_a, min_b),
        strict_sign_change=min_delta < 0 < max_delta,
    )

    target = -base_delta / NET
    proof = {"target_gain_difference_cents": target, "min_gain_difference_cents": min_a - max_b,
             "max_gain_difference_cents": max_a - min_b}
    if target.denominator != 1:
        proof["reason"] = "NON_INTEGRAL_TARGET"
    elif not min_a - max_b <= target.numerator <= max_a - min_b:
        # Не строим потенциально огромный сдвиг за границами достижимого.
        proof["reason"] = "OUTSIDE_REACHABLE_BOUNDS"
    else:
        shift = target.numerator
        intersection = bits_a & (bits_b << shift if shift >= 0 else bits_b >> -shift)
        if intersection:
            gain_a = (intersection & -intersection).bit_length() - 1
            gain_b = gain_a - shift
            proof["reason"] = "INTERSECTION"
            result["zero_witness"] = witness(gain_a, gain_b)
        else:
            proof["reason"] = "NO_BITSET_INTERSECTION"
    result["zero_status"] = "ATTAINABLE" if result["zero_witness"] is not None else "NOT_ATTAINABLE"
    result["zero_proof"] = proof
    return result


def analyze(book_a, book_b, mode, cap):
    """Вернуть точные границы, достижимые состояния и отдельную проверку нуля.

    mode - COMMON либо INDEPENDENT, cap - bool. Q, S, L, P положительные
    целые, цены - центы, NAV - точное Fraction или int. Выпуск с Q=0
    передается отсутствующей позицией. Реальная глубина и исполнение UNKNOWN.
    """
    if mode not in ("COMMON", "INDEPENDENT"):
        raise ValueError("mode должен быть COMMON или INDEPENDENT")
    if type(cap) is not bool:
        raise ValueError("cap должен быть bool")
    a = _normalize_book(book_a)
    b = _normalize_book(book_b)
    result = _empty_result(a, b, mode, cap)
    try:
        return _analyze(a, b, mode, cap, result)
    except (MemoryError, KeyboardInterrupt) as exc:
        # Если расчет прерван уже после нахождения границ, не сдаем частичное
        # утверждение как доказанное полное исследование.
        for key in ("min_delta_cents", "max_delta_cents", "min_witness", "max_witness", "strict_sign_change", "zero_witness", "zero_proof"):
            result[key] = None
        result.update(status="UNKNOWN", reason="INTERRUPTED" if isinstance(exc, KeyboardInterrupt) else "RESOURCE_LIMIT", zero_status="NOT_DEFINED")
        return result
