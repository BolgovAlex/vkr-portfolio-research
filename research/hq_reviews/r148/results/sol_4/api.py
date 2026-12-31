"""Переоценка совместного решения на исходном сигнале"""

SLIP_BP = 100


def _scenario(row):
    from r148 import feed

    baseline = row["plans"][0]
    if baseline is None:
        return None

    signal = {k: row[k] for k in ("x", "c", "e", "due", "remaining")}
    ordinary = feed.old.pair(signal, SLIP_BP)
    fixed = feed.point(signal, baseline["best"]["q"], 0, SLIP_BP)
    best = feed.solve(signal, ordinary["a"], 0, SLIP_BP)
    return signal, ordinary, fixed, best


def reprice(row):
    """Доли входящего капитала до зачисления выручки при сдвиге на 1%"""
    case = _scenario(row)
    if case is None or case[3] is None:
        return dict(status="STOP", stock=None, fixed_free=None, fixed_min=None)
    _, _, fixed, best = case
    return dict(
        status="OK",
        stock=best["stock"],
        fixed_free=fixed["free"],
        fixed_min=min(fixed["margins"]),
    )
