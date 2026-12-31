"""Публикация сводных величин только при достаточной поддержке"""

from math import fsum


def sign(value):
    return int(value > 0) - int(value < 0)


def support(values):
    return sum(v != 0 for v in values)


def minus(x, y):
    return tuple(a - b for a, b in zip(x, y, strict=True))


def weighted(x, w):
    return tuple(a * b for a, b in zip(x, w, strict=True))


def releasable(parts, prior):
    # Проверяем компоненты и соседние агрегаты до перевода в процентные пункты
    seen = list(prior)
    for row in parts:
        if support(row) < 5:
            return False
        for other in seen:
            for direction in (1, -1):
                n = sum(a != direction * b for a, b in zip(row, other, strict=True))
                if 0 < n < 5:
                    return False
        seen.append(row)
    return True


def pct(value):
    return round(100 * value, 6)


def disclosure(pair, x, y, wx, wy, result, public):
    """Связанные поля одного разложения выходят совместно или скрываются"""
    a, b = weighted(x, wx), weighted(y, wy)
    own = minus(a, b)
    ok = releasable((a, b, own), public)
    if ok:
        public.extend((a, b, own))
    row = dict(pair=pair, windows=len(x), own_status="OK" if ok else "SUPPRESSED",
               x_es_pct=pct(fsum(a)) if ok else None, y_es_pct=pct(fsum(b)) if ok else None,
               own_pp=pct(result["own"]) if ok else None, own_sign=sign(result["own"]))

    for name, cross in (("paired", weighted(x, wy)), ("reverse", weighted(y, wx))):
        # Обе поправки прибавляются к своей парной разности
        if name == "paired":
            diff, correction = minus(cross, b), minus(a, cross)
        else:
            diff, correction = minus(a, cross), minus(cross, b)
        block = (cross, diff, correction)
        allowed = ok and releasable(block, public)
        if allowed:
            public.extend(block)
        row[name + "_status"] = "OK" if allowed else "SUPPRESSED"
        row[name + "_sign"] = sign(result[name])
        row[name + "_support"] = support(diff)
        row[name + "_correction_support"] = support(correction)
        row[name + "_cross_pct"] = pct(fsum(cross)) if allowed else None
        row[name + "_pp"] = pct(result[name]) if allowed else None
        row[name + "_correction_pp"] = pct(fsum(correction)) if allowed else None

    common = tuple(map(min, wx, wy))
    # Не раскрываем малую массу и ее дополнение через вычитание из единицы
    counts = [support(common), support(minus(wx, common)), support(minus(wy, common))]
    show = not any(0 < n < 5 for n in counts)
    row.update(shared_windows=counts[0], x_tail_windows=support(wx), y_tail_windows=support(wy),
               overlap_status="OK" if show else "SUPPRESSED",
               overlap_pct=pct(result["overlap"]) if show else None)
    return row


def section(data):
    main = data["comparisons"][0]
    return f"""### Разность средних потерь в худших годовых окнах

Основной контраст H и M на {main['windows']} окнах равен {main['own_pp']} п.п. Окна перекрываются"""
