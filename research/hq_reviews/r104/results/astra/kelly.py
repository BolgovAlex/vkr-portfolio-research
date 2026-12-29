"""Аналитическая цель Келли для двух учебных бумаг R104"""

MICRO_PER_CENT = 10_000


def _pair(values, name, minimum):
    if values is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(values) is not tuple or len(values) != 2:
        raise ValueError(f"STOP {name} shape")
    if any(v is None for v in values):
        raise ValueError(f"UNKNOWN {name} component")
    if any(type(v) is not int or v < minimum for v in values):
        raise ValueError(f"STOP {name} type or range")


def target(nav, old, codes, marks):
    """Доли R103 в целых акциях. NAV включает номинал непогашенных требований"""
    if nav is None or codes is None:
        raise ValueError("UNKNOWN nav or codes")
    _pair(old, "old", 0)
    _pair(marks, "marks", 1)
    if type(nav) is not int or nav <= 0:
        raise ValueError("STOP nav")
    if type(codes) is not str or len(codes) != 2 or any(c not in "UND" for c in codes):
        raise ValueError("STOP codes")
    units = tuple(m * MICRO_PER_CENT for m in marks)
    if sum(n * p for n, p in zip(old, units)) > nav:
        raise ValueError("STOP shares exceed NAV")

    def lots(n, c, p):
        if c == "D":
            return 0
        if c == "N" and 10 * n * p <= nav:
            return n
        return nav // (10 * p)

    return tuple(lots(n, c, p) for n, c, p in zip(old, codes, units))
