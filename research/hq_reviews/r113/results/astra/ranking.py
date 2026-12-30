"""Отбор восьми выпусков TEST по оценкам в момент решения"""

from fractions import Fraction


def ordered(scores):
    """Точное убывание прогноза, затем возрастание ключа"""
    return sorted(scores, key=lambda key: (-scores[key], key))


def scores(rows):
    if not isinstance(rows, list) or len(rows) != 500:
        raise ValueError("STOP expected 500 rows")
    h, b, values = {}, {}, {}
    step = None
    for row in rows:
        try:
            if not isinstance(row, dict):
                raise ValueError("STOP row")
            t, key, total, raw = (row[field] for field in ("step", "key", "h_sum", "b"))
            if not all(isinstance(v, str) for v in (t, key, total, raw)):
                raise ValueError("STOP fields")
            if not 72 <= int(t) <= 599 or str(int(t)) != t or step not in (None, t):
                raise ValueError("STOP step")
            step = t
            if (len(key) != 4 or not key.startswith("T") or not key[1:].isascii()
                    or not key[1:].isdigit() or int(key[1:]) >= 600 or key in h):
                raise ValueError("STOP key")
            h[key] = int(total)
            if raw not in values:
                values[raw] = Fraction(raw)
            b[key] = values[raw]
        except (KeyError, TypeError, ZeroDivisionError) as error:
            raise ValueError("STOP invalid prediction") from error
    return h, b


def top(rows):
    """Два списка ключей H и B из строк DictReader одного шага"""
    h, b = scores(rows)
    # Делитель 60 одинаков для всех H, порядок сумм совпадает с порядком средних
    return ordered(h)[:8], ordered(b)[:8]
