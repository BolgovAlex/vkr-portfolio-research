"""Точные границы для одной строки wide и минимум исправлений по группам веса"""


def count(row, key):
    if not isinstance(row, dict) or not isinstance(row.get(key), str):
        raise ValueError(f"Ожидается строковое поле {key}")
    text = row[key]
    if not text:
        return None
    if not text.isascii() or not text.isdecimal():
        raise ValueError(f"Неверная численность {key}")
    return int(text)


def _groups(row):
    """Тройки в порядке без положительного конца, неполные с ним, полные"""
    n, incomplete, no_positive = (count(row, k) for k in
                               ("full", "full_incomplete", "full_no_positive"))
    if (n is None or incomplete is None or no_positive is None
            or not 0 <= no_positive <= incomplete <= n):
        raise ValueError("Нарушена разбивка full")
    full = (no_positive, incomplete - no_positive, n - incomplete)
    size, label = count(row, "p_features"), count(row, "p_label")
    if size is not None and size > n:
        raise ValueError("p9 больше full")
    if label is not None and (size is None or label > size or label > full[2]):
        raise ValueError("Недопустимое число известных меток")
    missing = None if label is None or size is None else size - label
    if size is not None and missing is not None and not 0 <= incomplete - missing <= n - size:
        raise ValueError("Неполные изменения не помещаются вне p9")

    inner = tuple(count(row, k) for k in
                  ("p60", "p60_incomplete", "p60_no_positive", "p60_incomplete_positive"))
    if all(x is None for x in inner):
        return full, missing, label, None
    k, bad, a, b = inner
    if k is None or bad is None or a is None or b is None:
        raise ValueError("Нарушена структура разбивки p60")
    if size is None or k > size or bad != a + b or bad > k:
        raise ValueError("Неверное разбиение p60 или вложение в p9")
    sub = (a, b, k - bad)
    if any(x > y for x, y in zip(sub, full)):
        raise ValueError("Категория p60 превышает соответствующую категорию full")
    if missing is not None and label is not None and (bad > missing or k - bad > label):
        raise ValueError("Категории p60 не помещаются в p9")
    return full, missing, label, sub


def overlap(row):
    """Пересечение неизвестных меток p9 с отсутствием положительного конца"""
    full, missing, _, sub = _groups(row)
    low = high = None
    if missing is not None:
        low = max(0, missing - full[1])
        high = min(missing, full[0])
        if sub is not None:
            low = max(low, sub[0])
            high = min(high, missing - sub[1])
        if low > high:
            raise ValueError("Несовместимые численности")
    return dict(missing=missing, low=low, high=high,
                p60_no_positive=None if sub is None else sub[0])


def partition(row, x):
    """Свидетель достижимости по группам без назначения идентичностей"""
    full, missing, label, sub = _groups(row)
    if missing is None or label is None:
        return None
    if type(x) is not int:
        raise ValueError("Пересечение должно быть целым")
    p9 = (x, missing - x, label)
    result = {"outside": tuple(a - b for a, b in zip(full, p9))}
    if sub is None:
        result["p9"] = p9
    else:
        result["p60"] = sub
        result["p9_only"] = tuple(a - b for a, b in zip(p9, sub))
    for j in range(3):
        column = [r[j] for r in result.values()]
        if min(column) < 0 or sum(column) != full[j]:
            raise ValueError("Пересечение не реализуется")
    return result


def minimum_repairs(histogram, percent):
    """Минимум разных пар и доказательство недостаточности на одну пару меньше"""
    if type(percent) is not int or not 0 < percent <= 100:
        raise ValueError("Требуется целый процент от 1 до 100")
    if any(type(w) is not int or not 1 <= w <= 60 or type(n) is not int or n < 0
           for w, n in histogram.items()):
        raise ValueError("Ожидаются целые веса от 1 до 60 и числа пар")
    calls = sum(w*n for w, n in histogram.items())
    goal = (calls * percent + 99) // 100
    if not goal:
        return dict(percent=percent, calls=0, target=0, minimum=0, covered=0,
                    heavier_pairs=0, heavier_calls=0, cutoff=None, tied=None, take=0,
                    one_less=None, excess=0)
    pairs = used = 0
    for weight, size in sorted(histogram.items(), reverse=True):
        if used + weight * size >= goal:
            take = (goal - used + weight - 1) // weight
            covered = used + weight * take
            return dict(percent=percent, calls=calls, target=goal, minimum=pairs+take,
                        covered=covered, heavier_pairs=pairs, heavier_calls=used,
                        cutoff=weight, tied=size, take=take, one_less=covered-weight,
                        excess=covered-goal)
        pairs += size
        used += weight * size
    raise AssertionError("Порог должен достигаться всеми парами")
