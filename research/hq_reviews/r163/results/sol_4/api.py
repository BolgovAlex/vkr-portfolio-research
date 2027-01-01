"""Локальная потребность при асимметричной цене R163"""

from r163 import feed


def _case(entries, fee, rho):
    higher = 0
    extra = [0 for _ in feed.GRID]
    sym_pass = [True for _ in feed.GRID]
    for entry in entries:
        sym = max(0.0, *(feed.demand(entry, fee, price, rho) for price in feed.SYM))
        buy = max(0.0, feed.demand(entry, fee, feed.BUY, rho))
        higher += int(buy - sym > feed.EPS)
        value = entry["base"][fee]
        for i, u in enumerate(feed.GRID):
            ordinary = feed.funded(value * sym, u)
            sym_pass[i] &= ordinary
            if ordinary and not feed.funded(value * buy, u):
                extra[i] += 1
    return {"higher": higher, "extra": extra}, sym_pass


def _analysis(rows):
    feed.require(bool(rows), "Календарь проб")
    result, half, changes = {}, {}, {}
    middle = feed.GRID.index(50)
    for fee in feed.FEES:
        key = str(fee)
        result[key], half[key], changes[key] = {}, {}, {}
        for book in feed.BOOKS:
            entries = tuple(row["books"][book] for row in rows)
            cases = {}
            lost = 0
            for rho in feed.GRID:
                counts, sym = _case(entries, fee, rho)
                cases[str(rho)] = counts
                extra = counts["extra"]
                lost += sum(ok and count > 0 for ok, count in zip(sym, extra, strict=True))
                if rho == 0:
                    half[key][book] = dict(SYM=sym[middle], BOX=sym[middle] and extra[middle] == 0)
            result[key][book] = cases
            changes[key][book] = lost
    return result, half, changes


def asymmetry(rows):
    """Вернуть счетчики higher и extra в порядке сетки контракта"""
    result, _, _ = _analysis(rows)
    return result
