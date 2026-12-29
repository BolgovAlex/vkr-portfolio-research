"""Вымышленные входы R105. Никаких обращений к архиву и файлам"""

SIZE = 600
KEYS = tuple(f"T{i:03}" for i in range(SIZE))
BPS = (-15, -10, -5, 0, 5, 10, 15)


def valid(t):
    if type(t) is not int or not 0 <= t < SIZE:
        raise ValueError("STOP TEST/step")


def mark(i, t):
    return 700 + (53 * i) % 8500 + (19 * t + 13 * i) % 701


def signal(t):
    valid(t)
    active = tuple(KEYS[(2 * t + i) % SIZE] for i in range(500))
    return {
        "step": t,
        "active": active,
        "h": active[:8],
        "b": active[:6] + active[8:10],
        "marks": {key: mark(i, t) for i, key in enumerate(KEYS)},
    }


def outcome(t):
    valid(t)
    prices = {}
    units = {}
    closes = {}
    for i, key in enumerate(KEYS):
        change = BPS[(t + 3 * i + 3) % 7]
        prices[key] = (mark(i, t) * (10000 + change) + 5000) // 10000
        units[key] = 50000 + 10000 * (i % 11) if (t + i) % 3 == 0 else 0
        closes[key] = mark(i, t + 1)
    return {"step": t, "prices": prices, "units": units, "close": closes}


def initial():
    return {"step": -1, "cash": 100_000_000_000, "old": {}, "marks": {}, "claims": {}}
