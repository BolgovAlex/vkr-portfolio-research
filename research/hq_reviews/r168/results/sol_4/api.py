"""Декомпозиция CRPS на фиксированных позициях книги M"""

from math import fsum

from r168 import feed


_EVENT = -0.05
_MIN_SUPPORT = 5


def _scores(samples, y):
    full = feed.crps(samples, y)
    # Отсечение сохраняет функцию распределения на соответствующей полуоси
    downside = feed.crps((min(x, 0) for x in samples), min(y, 0))
    upside = feed.crps((max(x, 0) for x in samples), max(y, 0))
    if abs(full - fsum((downside, upside))) > feed.EPS:
        raise ValueError("Разложение CRPS по полуосям")
    return full, downside, upside


def _enough(values):
    return sum(abs(value) > feed.EPS for value in values) >= _MIN_SUPPORT


def _mean_bp(values):
    return round(10000 * fsum(values) / len(values), 6)


def _public_gains(deltas):
    full, down, up = zip(*deltas, strict=True) if deltas else ((), (), ())
    publish_full = _enough(full)
    # Из тройки можно восстановить обе части и разность между ними
    differences = (
        (a - b for a, b in zip(full, down, strict=True)),
        (a - b for a, b in zip(full, up, strict=True)),
        (a - b for a, b in zip(down, up, strict=True)),
    )
    publish_parts = publish_full and _enough(down) and _enough(up) and all(map(_enough, differences))
    return {
        "full": _mean_bp(full) if publish_full else None,
        "downside": _mean_bp(down) if publish_parts else None,
        "upside": _mean_bp(up) if publish_parts else None,
    }


def regions(rows):
    """Счетчики и разрешенные средние R168 по книге M"""
    months = set()
    deltas = []
    better = tied = worse = events = 0
    alerts = dict.fromkeys(feed.LAWS, 0)
    changed_downside = dict.fromkeys(feed.LAWS, 0)
    for row in rows:
        month = row["day"][:7]
        if month in months:
            raise ValueError("Повтор исходного месяца")
        months.add(month)
        if not row["ready"]:
            continue

        book = row["books"]["M"]
        y, fee = book["y"], book["fee"]
        events += y <= _EVENT
        scores = {}
        for law in feed.LAWS:
            samples = book["samples"][law]
            scores[law] = _scores(samples, y)

            restored = tuple(x + fee for x in samples)
            restored_scores = _scores(restored, y + fee)
            if abs(restored_scores[0] - scores[law][0]) > feed.EPS:
                raise ValueError("Полный CRPS изменился при общем сдвиге")
            changed_downside[law] += abs(restored_scores[1] - scores[law][1]) > feed.EPS
            alerts[law] += 10 * sum(x <= _EVENT for x in samples) >= len(samples)

        diff = tuple(a - b for a, b in zip(scores["H"], scores["MIX"], strict=True))
        deltas.append(diff)
        if diff[0] > feed.EPS:
            better += 1
        elif diff[0] < -feed.EPS:
            worse += 1
        else:
            tied += 1

    return {
        "calendar": len(months),
        "active": len(deltas),
        "events": events,
        "better": better,
        "tied": tied,
        "worse": worse,
        "gains": _public_gains(deltas),
        "alerts": alerts,
        "changed_downside": changed_downside,
    }
