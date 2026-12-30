"""Точные границы непрерывности по размерам и пересечениям соседей."""

from collections import deque


def _validate(fs, ks):
    if type(fs) is not list or type(ks) is not list:
        raise ValueError("STOP: fs и ks должны быть списками")
    if len(ks) != max(0, len(fs) - 1):
        raise ValueError("STOP: длина ks должна совпадать с числом соседних пар")
    for name, items in (("fs", fs), ("ks", ks)):
        for t, value in enumerate(items):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"STOP: {name}[{t}] не является неотрицательным целым или None")
    for t, k in enumerate(ks):
        if k is not None and any(f is not None and k > f for f in (fs[t], fs[t + 1])):
            raise ValueError(f"STOP: ks[{t}] больше соседнего размера F")


def spans(fs, ks, h):
    """Пары (low, high) для пересечения F[t-h], …, F[t], иначе None."""
    if type(h) is not int or h <= 0:
        raise ValueError("STOP: h должно быть положительным целым")
    _validate(fs, ks)
    out = [None] * len(fs)
    cumulative = [0] * len(fs)
    minima = deque()
    consecutive = 0
    for t in range(1, len(fs)):
        previous, current, kept = fs[t - 1], fs[t], ks[t - 1]
        if previous is None or current is None or kept is None:
            minima.clear()
            consecutive = 0
            continue

        cumulative[t] = cumulative[t - 1] + previous - kept
        consecutive += 1
        start = t - h
        while minima and minima[0] < start:
            minima.popleft()
        while minima and ks[minima[-1]] >= kept:
            minima.pop()
        minima.append(t - 1)

        if consecutive >= h:
            loss = cumulative[t] - cumulative[start]
            out[t] = (max(0, fs[start] - loss), ks[minima[0]])
    return out


def age_histories(fs, ks, oldest):
    """Возраст по числу пройденных соседних пар в известных отрезках."""
    _validate(fs, ks)
    if type(oldest) is not bool:
        raise ValueError("STOP: oldest должен быть логическим")
    out = []
    for t, f in enumerate(fs):
        if f is None:
            out.append(None)
            continue
        previous = out[-1] if t else None
        keep = ks[t - 1] if t else None
        if previous is None or keep is None:
            out.append({0: f} if f else {})
            continue

        survivors = keep
        ages = {0: f - keep} if f > keep else {}
        for age in sorted(previous, reverse=oldest):
            selected = min(previous[age], survivors)
            if selected:
                ages[age + 1] = selected
                survivors -= selected
            if survivors == 0:
                break
        out.append(ages)
    return out
