"""Точные границы пересечения по мощностям множеств"""


def bounds(n, b, k):
    """Вернуть минимум и максимум числа затронутых выпусков в наборе размера k"""
    for name, value in (("n", n), ("b", b), ("k", k)):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError(f"{name} должно быть неотрицательным целым")
    if b is not None and n is not None and b > n:
        raise ValueError("Число затронутых выпусков превышает состав")
    if None in (n, b, k) or k > n:
        return None
    return max(0, k + b - n), min(k, b)


def three_union_bounds(n, b, k):
    """Вернуть границы числа разных затронутых выпусков в объединении трех наборов"""
    one = bounds(n, b, k)
    if one is None:
        return None
    return one[0], min(b, 3 * k)
