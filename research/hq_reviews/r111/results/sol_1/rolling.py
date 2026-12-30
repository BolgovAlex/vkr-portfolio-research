"""Замена одной строки на общих столбцах с фиксированным началом координат."""

from math import fsum

def common_columns(old_keys, old_rows, new_keys, new_rows):
    """Пересечение в порядке первого окна, без зависимости от номера второго слота."""
    from moments import _width

    if len(set(old_keys)) != len(old_keys) or len(set(new_keys)) != len(new_keys):
        raise ValueError("STOP: повтор ключа столбца")
    if _width(old_rows) != len(old_keys) or _width(new_rows) != len(new_keys):
        raise ValueError("STOP: ключи не совпадают с числом столбцов")
    later_position = {key: i for i, key in enumerate(new_keys)}
    positions = [(i, later_position[key]) for i, key in enumerate(old_keys) if key in later_position]
    keys = tuple(old_keys[i] for i, _ in positions)
    old = [[row[i] for i, _ in positions] for row in old_rows]
    new = [[row[j] for _, j in positions] for row in new_rows]
    return keys, old, new


def replace_first(matrix, incoming):
    """Средние, ковариация и ее числители после удаления первой строки."""
    from moments import _width

    width = _width(matrix)
    if type(incoming) is not list or _width([incoming]) != width:
        raise ValueError("STOP: форма новой строки не совпадает с матрицей")
    origin = matrix[0]
    shifted = [[value - anchor for value, anchor in zip(row, origin)] for row in matrix]
    drop = shifted[0]
    add = [value - anchor for value, anchor in zip(incoming, origin)]
    columns = tuple(zip(*shifted))
    n = len(matrix)
    totals = [fsum((fsum(col), -drop[i], add[i])) for i, col in enumerate(columns)]
    means = [fsum((anchor, value / n)) for anchor, value in zip(origin, totals)]
    cov = [[0.0] * width for _ in range(width)]
    numerators = [[0.0] * width for _ in range(width)]
    denominator = n * n
    for i in range(width):
        for j in range(i, width):
            q = fsum(x * y for x, y in zip(columns[i], columns[j]))
            updated_q = fsum((q, -drop[i] * drop[j], add[i] * add[j]))
            value = fsum((n * updated_q, -totals[i] * totals[j]))
            numerators[i][j] = numerators[j][i] = value
            cov[i][j] = cov[j][i] = value / denominator
    return means, cov, numerators, denominator
